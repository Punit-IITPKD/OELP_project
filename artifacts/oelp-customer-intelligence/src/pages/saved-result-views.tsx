import { useState } from 'react';
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';

type Row = Record<string, unknown>;
export type SavedOutput = {
  section: string;
  output: string;
  horizon_days?: number | null;
  currency?: string | null;
  requested?: number | null;
  delivered?: number | null;
  eligible?: number | null;
  state: string;
  estimand?: string | null;
};

function object(value: unknown): value is Row {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value));
}
function rows(value: unknown) {
  return Array.isArray(value) ? value.filter(object) : [];
}
function scalar(value: unknown) {
  if (typeof value === 'string' || typeof value === 'number') return String(value);
  if (value === true) return 'Yes';
  if (value === false) return 'No';
  return 'Unavailable';
}
function percent(value: unknown) {
  return typeof value === 'number' ? (value * 100).toFixed(1) + '%' : 'Unavailable';
}
function title(value: unknown) {
  return scalar(value).replaceAll('_', ' ');
}

export function FunctionalCurve({ label, values, grid, representation, component = false }: {
  label: string; values: unknown; grid: Row; representation: Row; component?: boolean;
}) {
  if (!Array.isArray(values) || !values.length || typeof grid.bin_days !== 'number' ||
      !values.every((value) => typeof value === 'number' && Number.isFinite(value))) return null;
  const width = grid.bin_days;
  const calendar = grid.alignment === 'calendar_end';
  const axis = calendar ? 'Days from calendar cutoff (bin end)' : 'Customer age in days (bin end)';
  const unit = component ? 'Component loading' : representation.shape_normalize === true ? 'Shape-normalized value' :
    representation.representation === 'notebook_log_rate' ? 'Log(1 + purchases per exposed day)' :
    representation.measure === 'gross' ? `${scalar(grid.currency)} gross per bin` : 'Purchases per exposed day';
  const points = values.map((value, index) => ({ day: width * (calendar ? index + 1 - values.length : index + 1), value }));
  return <figure style={{ margin: '1rem 0', minWidth: 0 }} aria-label={label}>
    <figcaption>{label} · {unit} · {width}-day bins</figcaption>
    <div style={{ width: '100%', minWidth: 0, height: 220 }} aria-hidden="true">
      <ResponsiveContainer width="100%" height="100%"><LineChart data={points} margin={{ top: 12, right: 15, bottom: 23, left: 0 }}>
        <CartesianGrid strokeDasharray="3 3" />
        <XAxis dataKey="day" type="number" domain={['dataMin', 'dataMax']} label={{ value: axis, position: 'insideBottom', offset: -12 }} />
        <YAxis width={62} tickFormatter={(value: number) => Number(value.toPrecision(3)).toString()} />
        <Tooltip labelFormatter={(value) => `${value} days`} />
        <Line dataKey="value" name={unit} stroke="#2b6652" strokeWidth={2.5} dot={false} isAnimationActive={false} />
      </LineChart></ResponsiveContainer>
    </div>
    <details><summary>View plotted values</summary>
      <DisplayTable label={label} headers={[axis, unit]} values={points.map(({ day, value }) => [String(day), String(value)])} />
    </details>
  </figure>;
}

function FittedFunctionalEvidence({ fit }: { fit: Row }) {
  const [component, setComponent] = useState(0);
  const grid = object(fit.grid) ? fit.grid : {};
  const configuration = object(fit.configuration) ? fit.configuration : {};
  const functions = Array.isArray(fit.component_functions) ? fit.component_functions : [];
  const ratios = Array.isArray(fit.training_explained_variance) ? fit.training_explained_variance : [];
  return <>
    <DisplayTable label="Fitted functional representation" headers={['Measure', 'Saved value']} values={[
      ['Fit information cutoff', scalar(configuration.train_information_cutoff)], ['Training customers', scalar(fit.training_customers)],
      ['Excluded training customers', scalar(fit.excluded_training_customers)], ['Training reconstruction RMSE', scalar(fit.training_rmse)],
      ['Grid alignment', title(grid.alignment)], ['Bin width', `${scalar(grid.bin_days)} days`], ['Bins', scalar(grid.bins)],
      ['Input measure', configuration.measure === 'gross' ? `${scalar(grid.currency)} gross per bin` : 'Purchases per exposed day'],
      ['Smoothing', title(configuration.smoothing)],
      ['Representation', configuration.representation === 'notebook_log_rate' ? 'Research FPCA on log purchase rates' : 'Saved discrete-grid PCA'], ['Shape normalized', scalar(configuration.shape_normalize)],
      ['Cumulative retained training variance', percent(fit.cumulative_retained_variance)],
    ]} />
    <FunctionalCurve label="Fitted mean function" values={fit.mean_curve} grid={grid} representation={configuration} />
    {functions.length > 0 && <>
      <label>Loading function <select value={Math.min(component, functions.length - 1)} onChange={(event) => setComponent(Number(event.target.value))}>
        {functions.map((_, index) => <option key={index} value={index}>Component {index + 1} · {percent(ratios[index])} training variance</option>)}
      </select></label>
      <FunctionalCurve label={`Component ${Math.min(component + 1, functions.length)} loading function`} values={functions[Math.min(component, functions.length - 1)]}
        grid={grid} representation={configuration} component />
    </>}
    <p className="oelp-visual-note">The mean summarizes training curves. Loadings describe fitted variation across bins. Retained variance and reconstruction error describe the representation in its stated scale.</p>
    {Array.isArray(fit.limitations) && <ul>{fit.limitations.filter((item): item is string => typeof item === 'string').map((item) => <li key={item}>{item}</li>)}</ul>}
  </>;
}

function DisplayTable({ label, headers, values }: { label: string; headers: string[]; values: string[][] }) {
  return <div className="oelp-heatmap-wrap" role="region" aria-label={label} tabIndex={0}>
    <table className="oelp-data-table">
      <thead><tr>{headers.map((header) => <th scope="col" key={header}>{header}</th>)}</tr></thead>
      <tbody>{values.map(([first, ...entries], index) => <tr key={index}><th scope="row">{first}</th>{entries.map((entry, column) => <td key={column}>{entry}</td>)}</tr>)}</tbody>
    </table>
  </div>;
}

function CountBars({ label, counts, unit }: { label: string; counts: unknown; unit: string }) {
  const entries = object(counts) ? Object.entries(counts)
    .filter((entry): entry is [string, number] => typeof entry[1] === 'number' && Number.isFinite(entry[1]) && entry[1] >= 0) : [];
  if (!entries.length) return <p className="oelp-no-reasons">This result has no saved {label.toLowerCase()}.</p>;
  const max = Math.max(...entries.map(([, count]) => count));
  return <div className="oelp-bars" role="group" aria-label={label}>
    {entries.map(([group, count]) => <div className="oelp-bar-row" key={group}>
      <span>{title(group)}</span>
      <div className="oelp-bar-track" aria-hidden="true"><i style={{ transform: 'scaleX(' + (max ? count / max : 0) + ')' }} /></div>
      <b>{count.toLocaleString()}<span className="oelp-sr-only"> {unit}</span></b>
    </div>)}
  </div>;
}

const forecastView: Record<string, { inputs: string[]; heading: string; message: string }> = {
  'stochastic-retention': {
    inputs: ['stochastic_retention'], heading: 'Released retention estimates',
    message: 'The recorded estimand defines what retention represents. An unobserved purchase does not establish confirmed churn.',
  },
  'purchase-clock': {
    inputs: ['purchase_clock', 'median_purchase_date'], heading: 'Released timing evidence',
    message: 'Open a customer profile to see saved purchase rhythm and available forecast points.',
  },
  'purchase-forecasting': {
    inputs: ['purchase_probability'], heading: 'Purchase probability coverage by horizon',
    message: 'The eligible and delivered populations describe support at each saved horizon. Probability estimates are available in customer profiles.',
  },
  'purchase-value': {
    inputs: ['purchase_window', 'conditional_spending', 'unconditional_revenue', 'next_order'], heading: 'Purchase windows and spending by scope',
    message: 'A purchase window and conditional spending apply when a purchase occurs within the supported horizon. Expected gross revenue is unconditional.',
  },
};

export function ForecastAvailability({ view, outputs }: { view: string; outputs: SavedOutput[] }) {
  const definition = forecastView[view];
  if (!definition) return null;
  const scopes = outputs.filter((output) => output.section === 'forecasts' && definition.inputs.includes(output.output));
  return <section className="oelp-block"><h3>{definition.heading}</h3>
    <p className="oelp-visual-note">{definition.message}</p>
    {scopes.length ? <DisplayTable label={definition.heading}
      headers={['Estimand', 'Horizon', 'Currency', 'Requested', 'Eligible', 'Delivered', 'Release state']}
      values={scopes.map((scope) => [title(scope.estimand ?? scope.output), scope.horizon_days ? scope.horizon_days + ' days' : 'Unavailable',
        scope.currency ?? '—', scalar(scope.requested), scalar(scope.eligible), scalar(scope.delivered), title(scope.state)])} />
      : <p className="oelp-no-reasons">The saved result did not report scope-level delivery for this view.</p>}
  </section>;
}

export function CohortRetentionHeatmap({ cells, configuration }: { cells: Row[]; configuration?: Row }) {
  const lookup = new Map<string, Row>();
  const ages = new Set<number>();
  const cohorts = new Set<string>();
  for (const cell of cells) {
    if (typeof cell.age !== 'number' || typeof cell.cohort_start !== 'string') continue;
    ages.add(cell.age);
    cohorts.add(cell.cohort_start);
    lookup.set(cell.cohort_start + ':' + cell.age, cell);
  }
  const columns = [...ages].sort((a, b) => a - b);
  const periodDays = typeof configuration?.period_days === 'number' ? configuration.period_days : null;
  const cohortDays = typeof configuration?.cohort_days === 'number' ? configuration.cohort_days : null;
  return <section className="oelp-block"><h3>Cohort retention by observation age</h3>
    {cohortDays && periodDays && <p className="oelp-visual-note">Customers enter {cohortDays}-day cohorts by first observed purchase. Observation age is measured in {periodDays}-day periods from each customer's first observed purchase.</p>}
    {lookup.size ? <div className="oelp-heatmap-wrap" role="region" tabIndex={0} aria-label="Cohort retention heatmap">
      <table className="oelp-heatmap"><thead><tr><th scope="col">Cohort start</th>{columns.map((age) => <th scope="col" key={age}>{periodDays ? `Days ${age * periodDays}–${(age + 1) * periodDays - 1}` : `Period ${age}`}</th>)}</tr></thead>
        <tbody>{[...cohorts].sort().map((cohort) => <tr key={cohort}><th scope="row">{cohort.slice(0, 10)}</th>
          {columns.map((age) => {
            const cell = lookup.get(cohort + ':' + age);
            const ratio = cell?.period_purchase_retention;
            const valid = cell?.mature === true && typeof ratio === 'number' && ratio >= 0 && ratio <= 1;
            const color = valid ? 'hsl(155 28% ' + (94 - 29 * ratio) + '%)' : '#f3f1e9';
            return <td key={age} style={{ background: color }}>
              {!cell ? '—' : valid ? percent(ratio) : 'Unavailable'}
              {cell && <small>{scalar(cell.active_members)} active · {scalar(cell.eligible_denominator)} eligible of {scalar(cell.members)} members<br />
                {cell.mature === true ? 'Mature' : cell.mature === false ? 'Immature' : 'Maturity unavailable'}</small>}
            </td>;
          })}
        </tr>)}</tbody>
      </table>
    </div> : <p className="oelp-no-reasons">No saved cohort cells were returned for this page.</p>}
    <p className="oelp-visual-note">Percentages use the saved period-purchase denominator. Blank cells were absent from the page.</p>
  </section>;
}

export function LifecycleTransitions({ transitions }: { transitions: Row[] }) {
  return <DisplayTable label="Lifecycle transitions" headers={['From', 'To', 'Period starts', 'Period ends', 'Count', 'Eligible source', 'Rate']}
    values={transitions.map((row) => [title(row.source), title(row.destination), scalar(row.start_cutoff), scalar(row.end_cutoff),
      scalar(row.count), scalar(row.source_denominator), percent(row.proportion)])} />;
}

export function DriftFeatures({ features }: { features: Row[] }) {
  return <DisplayTable label="Descriptive distribution comparison" headers={['Feature', 'Baseline support', 'Current support', 'KS distance']}
    values={features.map((row) => [title(row.feature), scalar(row.reference_support), scalar(row.current_support), scalar(row.ks_distance)])} />;
}

function RevenueTotals({ payload }: { payload: Row }) {
  const amount = (value: unknown) => {
    const amount = object(value) ? value.amount : value;
    return amount == null ? 'Unavailable' : [payload.currency, amount].filter((part) => part != null).map(scalar).join(' ');
  };
  return <DisplayTable label="Saved gross exposure scope" headers={['Measure', 'Saved value']}
    values={[
      ['Forecast horizon', payload.days == null ? 'Unavailable' : scalar(payload.days) + ' days'],
      ['Forecast eligible', scalar(payload.forecast_eligible)],
      ['Matched with reference', scalar(payload.paired)],
      ['Expected portfolio gross', amount(payload.projected_total)],
      ['Expected gross with matched reference', amount(payload.paired_forecast_total)],
      ['Reference gross for matched forecasts', amount(payload.paired_reference_total)],
      ['Signed reference shortfall', amount(payload.signed_portfolio_shortfall)],
      ['Positive exposure', amount(payload.summed_positive_exposure)],
    ]} />;
}

function CampaignResults({ payload }: { payload: Row }) {
  const scenarios = rows(payload.scenarios);
  return <>
    <p>Ranking strategy {title(payload.ranking)} · {scalar(payload.days)} days · {scalar(payload.currency)}</p>
    {!scenarios.length && <p className="oelp-no-reasons">This saved aggregate has no scenario accounting. Open the authorized records for the allocations available in this result.</p>}
    {scenarios.map((scenario, index) => {
      const accounting = object(scenario.accounting) ? scenario.accounting : {};
      return <section key={index}>
        <h4>{typeof scenario.scenario_id === 'string' ? scenario.scenario_id : 'Scenario ' + (index + 1)}</h4>
        <DisplayTable label="Scenario accounting and exclusions" headers={['Measure', 'Saved value']}
          values={[
            ['Requested', scalar(accounting.requested)], ['Scientifically eligible', scalar(accounting.scientific_eligible)],
            ['Selected', scalar(scenario.selected_count)], ['Missing required evidence', scalar(accounting.missing_input)],
            ['Contact or segment restrictions', scalar(accounting.contact_excluded)],
            ['Contact or segment caps', scalar(accounting.allocation_limit_excluded)], ['Over budget', scalar(accounting.budget_excluded)],
            ['Budget', scalar(scenario.budget)], ['Total cost', scalar(scenario.cost)], ['Remaining budget', scalar(scenario.remaining_budget)],
            ['Assumed probability gain', percent(scenario.absolute_probability_gain)],
            ['Hypothetical incremental gross', scalar(scenario.hypothetical_incremental_gross)],
          ]} />
      </section>;
    })}
  </>;
}

export function RetentionSelections({ scenarios }: { scenarios: Row[] }) {
  return <div>{scenarios.map((scenario, index) => {
    const selected = Array.isArray(scenario.selected_ids) ? scenario.selected_ids.filter((id): id is string => typeof id === 'string') : [];
    return <details key={index}>
      <summary>{scalar(scenario.scenario_id)} · {selected.length} selected customers</summary>
      {selected.length ? <ul className="oelp-selected-customers">{selected.map((id) => <li key={id}>{id}</li>)}</ul>
        : <p>No selected customers were returned.</p>}
    </details>;
  })}</div>;
}

export function SavedAnalyticsView({ view, payload }: { view: string; payload: Row }) {
  if (view === 'executive-overview') {
    const periods = rows(payload.periods).flatMap((period) => object(period.interval) && typeof period.interval.start === 'string'
      ? [{ start: period.interval.start.slice(0, 10), purchases: period.purchases_observed,
        customers: period.active_customers, covered: period.covered }] : []);
    if (!periods.length) return <p className="oelp-no-reasons">No saved observation periods were returned.</p>;
    return <section className="oelp-block"><h3>Purchases and active customers by observed period</h3>
      <div className="oelp-chart" aria-hidden="true"><ResponsiveContainer><BarChart data={periods} margin={{ top: 12, right: 8, left: 0, bottom: 6 }}>
        <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="start" /><YAxis allowDecimals={false} /><Tooltip />
        <Bar dataKey="purchases" name="Observed purchases" fill="#417259" isAnimationActive={false} />
        <Bar dataKey="customers" name="Active customers" fill="#c59b67" isAnimationActive={false} />
      </BarChart></ResponsiveContainer></div>
      <DisplayTable label="Saved activity and period coverage" headers={['Start', 'Observed purchases', 'Active customers', 'Period covered']}
        values={periods.map((period) => [period.start, scalar(period.purchases), scalar(period.customers), scalar(period.covered)])} />
    </section>;
  }
  if (view === 'data-quality') {
    return <section className="oelp-block"><h3>Reconciliation and observation support</h3>
      <DisplayTable label="Reconciled row counts" headers={['Stage', 'Saved result']}
        values={[
          ['Source rows', scalar(payload.source_rows)], ['Canonical rows', scalar(payload.canonical_rows)],
          ['Verified purchases', scalar(payload.verified_purchases)], ['Rejected', scalar(payload.rejected_rows)],
          ['Quarantined', scalar(payload.quarantined_rows)], ['Duplicate rows', scalar(payload.duplicate_rows)],
          ['Monetary coverage', percent(payload.amount_coverage)], ['Observation verified', scalar(payload.observation_verified)],
        ]} />
    </section>;
  }
  if (view === 'behavioral-change') return <section className="oelp-block"><h3>Customers by observed change direction</h3><CountBars label="Behavioral change groups" counts={payload.counts} unit="customers" /></section>;
  if (view === 'prediction-reliability') {
    const horizons = rows(payload.horizons);
    return horizons.length ? <section className="oelp-block"><h3>Reliability on saved evaluation evidence</h3>
      <DisplayTable label="Reliability by forecast horizon"
        headers={['Horizon', 'State', 'Scored', 'Evaluation population', 'Brier', 'Baseline Brier', 'Log loss', 'Baseline log loss', 'Window coverage', 'Mature purchasers', 'Window abstentions']}
        values={horizons.map((row) => {
          const score = object(row.score) ? row.score : {};
          const baseline = object(row.baseline) ? row.baseline : {};
          const window = object(row.window) ? row.window : {};
          return [scalar(row.days) + ' days', title(row.status), scalar(score.count), scalar(score.population), scalar(score.brier), scalar(baseline.brier),
            scalar(score.log_loss), scalar(baseline.log_loss), percent(window.empirical_coverage), scalar(window.mature_purchasers), scalar(window.abstained)];
        })} />
      {horizons.map((row) => {
        const bins = object(row.score) ? rows(row.score.reliability) : [];
        return bins.length > 0 && <details key={scalar(row.days)}><summary>{scalar(row.days)}-day calibration bins</summary>
          <DisplayTable label={`${scalar(row.days)}-day calibration`} headers={['Probability bin', 'Count', 'Mean predicted', 'Observed purchase fraction']}
            values={bins.map((bin) => [`${percent(bin.lower)} to ${percent(bin.upper)}`, scalar(bin.count), percent(bin.predicted), percent(bin.observed)])} />
        </details>;
      })}
      {object(payload.monetary_metrics) && Object.keys(payload.monetary_metrics).length > 0 && <DisplayTable label="Monetary model evaluation"
        headers={['Estimand', 'Scored', 'MAE', 'Baseline MAE', 'RMSE', 'Baseline RMSE', 'Bias']}
        values={Object.entries(payload.monetary_metrics).filter((entry): entry is [string, Row] => object(entry[1])).map(([key, score]) => {
          const value = object(payload.monetary_baselines) ? payload.monetary_baselines[key] : null;
          const baseline = object(value) ? value : {};
          return [title(key), scalar(score.count), scalar(score.mae), scalar(baseline.mae), scalar(score.rmse), scalar(baseline.rmse), scalar(score.bias)];
        })} />}
    </section> : <p className="oelp-no-reasons">No horizon-level reliability evidence was returned.</p>;
  }
  if (view === 'revenue-exposure') return <section className="oelp-block"><h3>Gross revenue and comparable reference</h3><RevenueTotals payload={payload} /></section>;
  if (view === 'retention-planning') return <section className="oelp-block"><h3>Saved campaign allocation</h3><CampaignResults payload={payload} /></section>;
  if (view === 'customer-trajectories') return <section className="oelp-block"><h3>Observation support across trajectory bins</h3>
    <p>{scalar(payload.eligible_count)} eligible trajectories out of {scalar(payload.customer_count)} customers.</p>
    <CountBars label="Observed and missing bins" counts={payload.bin_observation_counts} unit="bins" />
  </section>;
  if (view === 'trajectory-clustering') {
    const fit = object(payload.fitted_evidence) ? payload.fitted_evidence : null;
    const curves = rows(payload.representative_curves);
    return <section className="oelp-block"><h3>Customers by trajectory cluster</h3>
      <CountBars label="Cluster assignments" counts={payload.cluster_sizes} unit="customers" />
      <p>Unassigned customers {scalar(payload.unassigned_count)}.</p>
      {fit ? <>
        <DisplayTable label="Cluster fitting evidence" headers={['Measure', 'Saved value']} values={[
          ['Alignment', title(object(fit.grid) ? fit.grid.alignment : null)], ['Stability (adjusted Rand index)', scalar(fit.cluster_stability_ari)],
          ['Silhouette', scalar(fit.cluster_silhouette)],
        ]} />
        {curves.length ? <>
          <p className="oelp-visual-note">Representative curves reconstruct the fitted cluster centers on the saved grid.</p>
          {curves.map((row) => <FunctionalCurve key={scalar(row.cluster_id)} label={`Reconstructed representative curve · ${scalar(row.cluster_id)}`}
            values={row.values} grid={object(fit.grid) ? fit.grid : {}} representation={object(fit.configuration) ? fit.configuration : {}} />)}
        </> : <p>The fitted result withheld representative curves under the existing cluster support and stability rules.</p>}
      </> : <p>This saved result predates preservation of fitted cluster curves. A new governed analysis can produce them where supported.</p>}
    </section>;
  }
  if (view === 'functional-data-analysis') return <section className="oelp-block"><h3>Functional reconstruction evidence</h3>
    <DisplayTable label="Saved functional analysis support" headers={['Measure', 'Saved value']}
      values={[
        ['Population', scalar(payload.population)], ['Eligible', scalar(payload.eligible)],
        ['Reconstruction evidence', title(payload.evidence)], ['Held-out reconstruction RMSE', scalar(payload.heldout_reconstruction_rmse)],
      ]} />
    {object(payload.fitted_evidence) ? <FittedFunctionalEvidence fit={payload.fitted_evidence} /> :
      <p className="oelp-no-reasons">This saved result predates preservation of the fitted mean, loadings and variance. A new governed analysis can produce them where supported.</p>}
  </section>;
  if (view === 'customer-lifecycle') {
    const periods = rows(payload.periods);
    const states = [...new Set(periods.flatMap((period) => object(period.counts) ? Object.keys(period.counts) : []))];
    return <section className="oelp-block"><h3>Lifecycle state populations</h3>
      {periods.length ? <DisplayTable label="Saved lifecycle states by cutoff"
        headers={['Cutoff', 'Known', 'First observed', 'Unassigned', ...states.map(title)]}
        values={periods.map((period) => [scalar(period.cutoff), scalar(period.known_population),
          scalar(period.first_observed), scalar(period.unassigned), ...states.map((state) => scalar(object(period.counts) ? period.counts[state] : null))])} />
        : <p className="oelp-no-reasons">No saved lifecycle periods were returned.</p>}
    </section>;
  }
  if (view === 'dataset-drift') {
    const scores = [
      { label: 'Brier score', values: payload.performance_brier_change, interpretation: 'Lower is better' },
      { label: 'Log loss', values: payload.performance_log_loss_change, interpretation: 'Lower is better' },
      { label: 'Coverage', values: payload.performance_coverage_change, interpretation: 'Higher indicates broader coverage' },
      { label: 'Monetary bias', values: payload.monetary_bias_change, interpretation: 'Signed change in bias' },
    ];
    const changeRows = scores.flatMap(({ label, values, interpretation }, index) => object(values)
      ? Object.entries(values).map(([scope, change]) => [label, index < 3 ? `${scope} days` : title(scope), scalar(change), interpretation]) : []);
    return <section className="oelp-block"><h3>Dataset composition change</h3>
    <DisplayTable label="Comparable populations" headers={['Measure', 'Baseline', 'Selected']}
      values={[
        ['Population', scalar(payload.reference_population), scalar(payload.current_population)],
        ['Invalid rows', scalar(payload.reference_invalid_rows), scalar(payload.current_invalid_rows)],
        ['Present in one dataset', scalar(payload.absent_from_current), scalar(payload.newly_observed)],
      ]} />
    {payload.segment_comparable === true && <>
      <h4>Baseline segments</h4><CountBars label="Baseline segment counts" counts={payload.segment_reference} unit="customers" />
      <h4>Selected segments</h4><CountBars label="Selected segment counts" counts={payload.segment_current} unit="customers" />
    </>}
    {changeRows.length > 0 && <><h4>Frozen-model performance change</h4>
      <DisplayTable label="Selected result minus baseline" headers={['Metric', 'Scope', 'Change', 'Interpretation']} values={changeRows} />
    </>}
  </section>;
  }
  return null;
}
