import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type {
  Phase10SavedSectionProjection,
} from '@workspace/api-client-react';

type BusinessIntelligenceDashboardProps = {
  statistics?: Phase10SavedSectionProjection | null;
  segmentation?: Phase10SavedSectionProjection | null;
  statisticsState?: string | null;
  statisticsReasons?: string[];
  statisticsLoading?: boolean;
  statisticsError?: boolean;
  onRetryStatistics?(): void;
  segmentationState?: string | null;
  segmentationReasons?: string[];
  segmentationLoading?: boolean;
  segmentationError?: boolean;
  onRetrySegmentation?(): void;
};

const count = (value: number | null | undefined) => value == null
  ? 'Not available'
  : new Intl.NumberFormat('en-GB', { maximumFractionDigits: 0 }).format(value);

const fraction = (value: number | null | undefined) => value == null
  ? 'Not available'
  : `${new Intl.NumberFormat('en-GB', { maximumFractionDigits: 1 }).format(value * 100)}%`;

const percentage = (value: number | null | undefined) => value == null
  ? 'Not available'
  : `${new Intl.NumberFormat('en-GB', { maximumFractionDigits: 2 }).format(value)}%`;

function currencyAmount(value: string | null | undefined, currency: string) {
  if (value == null) return 'Not available';
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return `${value} ${currency}`;
  try {
    return new Intl.NumberFormat('en-GB', {
      style: 'currency',
      currency,
      maximumFractionDigits: 2,
    }).format(numeric);
  } catch {
    return `${value} ${currency}`;
  }
}

function reasonFor(
  group: { unavailable_reason?: string | null; limitations?: string[] } | undefined,
  fallback: string,
) {
  if (group?.unavailable_reason) return group.unavailable_reason;
  if (group?.limitations?.length) return group.limitations.join(' ');
  return fallback;
}

function MetricCard({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return <div className="bi-metric">
    <span>{label}</span>
    <strong>{value}</strong>
    {detail && <small>{detail}</small>}
  </div>;
}

function SectionStatus({
  title,
  state,
  reasons = [],
  fallback,
  loading = false,
  error = false,
  onRetry,
}: {
  title: string;
  state?: string | null;
  reasons?: string[];
  fallback: string;
  loading?: boolean;
  error?: boolean;
  onRetry?: () => void;
}) {
  if (loading) return <p role="status">Loading saved {title.toLowerCase()}…</p>;
  if (error) return <div className="bi-unavailable" role="alert">
    <strong>{title} unavailable</strong>
    <span>Could not load this saved section.</span>
    {onRetry && <button type="button" className="bi-retry" onClick={onRetry}>Retry {title.toLowerCase()}</button>}
  </div>;
  return <div className="bi-unavailable" role="status">
    <strong>{state ?? 'Not present in saved result'}</strong>
    <span>{reasons.length ? reasons.join(' ') : fallback}</span>
  </div>;
}

function CustomerGrowth({
  rows,
  state,
  reasons,
}: {
  rows: NonNullable<Phase10SavedSectionProjection['monthly_customer_trends']>;
  state?: string | null;
  reasons: string[];
}) {
  if (!rows.length) return <SectionStatus
    title="Customer growth"
    state={state}
    reasons={reasons}
    fallback="Monthly customer trends were not included in this saved result."
  />;

  const chartRows = rows.map((row) => ({
    month: row.month,
    newCustomers: row.status === 'unavailable' ? null : row.newly_observed_customers,
    returningCustomers: row.status === 'unavailable' ? null : row.returning_customers,
    activeCustomers: row.status === 'unavailable' ? null : row.active_customers,
  }));

  return <>
    <div className="bi-chart" role="img" aria-label="Monthly new, returning and active customers">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={chartRows} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="month" minTickGap={22} />
          <YAxis allowDecimals={false} width={42} />
          <Tooltip />
          <Line type="monotone" dataKey="newCustomers" name="Newly observed" stroke="#587f69" connectNulls={false} />
          <Line type="monotone" dataKey="returningCustomers" name="Returning" stroke="#c99c58" connectNulls={false} />
          <Line type="monotone" dataKey="activeCustomers" name="Active" stroke="#526b91" connectNulls={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
    <div className="bi-table-wrap" role="region" aria-label="Monthly customer trend values" tabIndex={0}>
      <table className="bi-table">
        <thead><tr><th>Month</th><th>Newly observed</th><th>Returning</th><th>Active</th><th>Coverage</th><th>Status</th></tr></thead>
        <tbody>{rows.map((row, index) => <tr key={`${row.month}-${index}`}>
          <th scope="row">{row.month}</th>
          <td>{row.status === 'unavailable' ? 'Not available' : count(row.newly_observed_customers)}</td>
          <td>{row.status === 'unavailable' ? 'Not available' : count(row.returning_customers)}</td>
          <td>{row.status === 'unavailable' ? 'Not available' : count(row.active_customers)}</td>
          <td>{fraction(row.coverage)}</td>
          <td>{row.status === 'unavailable' ? row.unavailable_reason ?? 'Unavailable for this month.' : `${row.coverage_status} · ${row.status}`}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <p className="bi-footnote">“Newly observed” means first seen within the supplied purchase history; it does not establish a customer’s first-ever purchase.</p>
    {reasons.length > 0 && <ul className="bi-limitations">{reasons.map((reason, index) => <li key={`${index}-${reason}`}>{reason}</li>)}</ul>}
  </>;
}

function RevenueByCurrency({
  currency,
  rows,
}: {
  currency: string;
  rows: NonNullable<Phase10SavedSectionProjection['monthly_revenue_trends']>;
}) {
  const chartRows = rows.map((month) => {
    const record = month.by_currency.find((item) => item.currency === currency);
    return {
      month: month.month,
      revenue: month.status === 'unavailable' || record?.status === 'unavailable' || record?.gross_purchase_revenue == null
        ? null
        : Number(record.gross_purchase_revenue),
    };
  });
  return <section className="bi-currency-panel" aria-label={`${currency} monthly revenue`}>
    <h4>Revenue in {currency}</h4>
    <div className="bi-chart" role="img" aria-label={`Monthly revenue in ${currency}`}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={chartRows} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="month" minTickGap={22} />
          <YAxis width={58} />
          <Tooltip formatter={(value) => currencyAmount(value == null ? null : String(value), currency)} />
          <Bar dataKey="revenue" name={`Revenue (${currency})`} fill="#587f69" />
        </BarChart>
      </ResponsiveContainer>
    </div>
    <div className="bi-table-wrap" role="region" aria-label={`${currency} monthly revenue values`} tabIndex={0}>
      <table className="bi-table">
        <thead><tr><th>Month</th><th>Revenue</th><th>Growth</th><th>Coverage</th><th>Status</th></tr></thead>
        <tbody>{rows.map((month, index) => {
          const record = month.by_currency.find((item) => item.currency === currency);
          const unavailable = month.status === 'unavailable' || record?.status === 'unavailable';
          return <tr key={`${month.month}-${index}`}>
            <th scope="row">{month.month}</th>
            <td>{unavailable ? 'Not available' : currencyAmount(record?.gross_purchase_revenue, currency)}</td>
            <td>{unavailable ? record?.unavailable_reason ?? month.unavailable_reason ?? 'Not available' : record?.growth_percentage == null ? record?.growth_unavailable_reason?.replaceAll('_', ' ') ?? record?.unavailable_reason ?? 'Not available' : `${record.growth_percentage}%`}</td>
            <td>{fraction(month.monetary_coverage)}</td>
            <td>{unavailable ? record?.unavailable_reason ?? month.unavailable_reason ?? 'Unavailable for this month.' : `${month.coverage_status} · ${record?.status ?? month.status}`}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
  </section>;
}

export default function BusinessIntelligenceDashboard({
  statistics,
  segmentation,
  statisticsState,
  statisticsReasons = [],
  statisticsLoading = false,
  statisticsError = false,
  onRetryStatistics,
  segmentationState,
  segmentationReasons = [],
  segmentationLoading = false,
  segmentationError = false,
  onRetrySegmentation,
}: BusinessIntelligenceDashboardProps) {
  const kpis = statistics?.business_kpis;
  const monetary = statistics?.monetary_kpis;
  const customerTrends = statistics?.monthly_customer_trends ?? [];
  const revenueTrends = statistics?.monthly_revenue_trends ?? [];
  const concentration = statistics?.customer_revenue_concentration;
  const contribution = segmentation?.revenue_contribution;
  const observations = [
    ...(statistics?.business_observations ?? []),
    ...(segmentation?.business_observations ?? []),
  ].filter((observation, index, all) => all.findIndex((item) => item.statement === observation.statement) === index);
  const revenueCurrencies = Array.from(new Set(revenueTrends.flatMap((month) => month.by_currency.map((item) => item.currency))));
  const start = kpis?.observation.start ? new Date(kpis.observation.start).toLocaleDateString('en-GB', { timeZone: 'UTC' }) : null;
  const end = kpis?.observation.end_exclusive
    ? new Date(kpis.observation.end_exclusive).toLocaleDateString('en-GB', { timeZone: 'UTC' })
    : null;

  return <section className="bi-dashboard" aria-label="Saved business intelligence">
    <style>{`
      .bi-dashboard{display:grid;gap:14px;margin:20px 0;color:#203b34}
      .bi-dashboard *{box-sizing:border-box}
      .bi-section{min-width:0;padding:16px;border:1px solid #e3dfd3;border-radius:8px;background:#fffefa}
      .bi-section h3{margin:0;color:#294b40;font:700 14px var(--app-font-serif,Georgia,serif)}
      .bi-section>p,.bi-footnote{margin:6px 0 12px;color:#5c6f65;font-size:11px;line-height:1.5}
      .bi-metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:9px;margin-top:12px}
      .bi-metric{min-width:0;padding:12px;border:1px solid #e9e6dc;border-radius:6px;background:#faf9f4}
      .bi-metric span{display:block;color:#5c6f65;font-size:10px}
      .bi-metric strong{display:block;margin-top:6px;color:#315548;font:600 17px var(--app-font-mono,monospace);overflow-wrap:anywhere}
      .bi-metric small{display:block;margin-top:5px;color:#718079;font-size:9px;line-height:1.4}
      .bi-chart{width:100%;height:230px;margin:12px 0}
      .bi-table-wrap{max-width:100%;overflow:auto}
      .bi-table{width:100%;border-collapse:collapse;font-size:10px}
      .bi-table th,.bi-table td{padding:8px;border-bottom:1px solid #e9e6dc;text-align:left;white-space:nowrap}
      .bi-table thead{background:#f6f4eb;color:#52665d}
      .bi-table tbody th{font-weight:600}
      .bi-currency-grid{display:grid;gap:12px}
      .bi-currency-panel{min-width:0;padding:12px;border:1px solid #e9e6dc;border-radius:6px}
      .bi-currency-panel h4{margin:0;color:#355548;font-size:12px}
      .bi-unavailable{display:grid;gap:5px;margin-top:10px;padding:12px;border:1px solid #e6e2d8;border-radius:6px;color:#5c6f65;background:#f8f7f1;font-size:11px;line-height:1.5}
      .bi-unavailable strong{color:#355548}
      .bi-retry{justify-self:start;border:0;padding:0;color:#315548;background:none;font-weight:700;text-decoration:underline;cursor:pointer}
      .bi-limitations{margin:8px 0 0;padding-left:18px;color:#5c6f65;font-size:10px;line-height:1.5}
      .bi-observations{display:grid;gap:7px;margin:10px 0 0;padding-left:18px;color:#4e6458;font-size:11px;line-height:1.5}
      @media(max-width:600px){.bi-section{padding:12px}.bi-chart{height:200px}.bi-table{font-size:9px}}
    `}</style>

    <section className="bi-section" aria-labelledby="bi-overview-heading">
      <h3 id="bi-overview-heading">Business overview</h3>
      <p>Backend-provided descriptive metrics for the saved result. Counts describe the observed purchase history.</p>
      {statisticsLoading || statisticsError || !statistics ? <SectionStatus
        title="Business overview"
        state={statisticsState}
        reasons={statisticsReasons}
        fallback="Business fields are not included in this saved result."
        loading={statisticsLoading}
        error={statisticsError}
        onRetry={onRetryStatistics}
      /> : kpis?.status === 'unavailable' ? <SectionStatus
        title="Business KPIs"
        state={kpis.status}
        reasons={[...kpis.limitations, ...(kpis.unavailable_reason ? [kpis.unavailable_reason] : [])]}
        fallback={reasonFor(kpis, 'The backend marked these business metrics unavailable.')}
      /> : kpis ? <>
        <div className="bi-metrics">
          <MetricCard label="Total customers" value={count(kpis.unique_customers)} />
          <MetricCard label="Purchases" value={count(kpis.completed_purchases)} />
          <MetricCard label="Repeat customers" value={count(kpis.repeat_customers)} />
          <MetricCard label="Repeat purchase rate" value={fraction(kpis.repeat_purchase_rate.value)} detail={`${count(kpis.repeat_purchase_rate.numerator)} of ${count(kpis.repeat_purchase_rate.denominator)} eligible buyers`} />
          {monetary?.status !== 'unavailable' && monetary?.by_currency.map((item) => item.status === 'unavailable' ? null : <div className="bi-currency-panel" key={`kpi-${item.currency}`}>
            <h4>{item.currency} revenue</h4>
            <div className="bi-metrics">
              <MetricCard label={`Gross revenue (${item.currency})`} value={currencyAmount(item.gross_purchase_revenue, item.currency)} detail={`${fraction(item.monetary_coverage)} monetary coverage`} />
              <MetricCard label="Average transaction value" value={currencyAmount(item.average_transaction_value, item.currency)} detail={`${count(item.monetary_purchase_count)} comparable purchases`} />
              {item.revenue_per_customer && (item.revenue_per_customer.status === 'unavailable'
                ? <MetricCard
                  label={`Revenue per eligible customer (${item.currency})`}
                  value={reasonFor(item.revenue_per_customer, 'Revenue per eligible customer is unavailable.')}
                />
                : <MetricCard label={`Revenue per eligible customer (${item.currency})`} value={currencyAmount(item.revenue_per_customer.value, item.currency)} detail={`${count(item.revenue_per_customer.eligible_customer_count)} eligible customers`} />)}
            </div>
          </div>)}
        </div>
        <p className="bi-footnote">
          Observation window: {start ?? 'start not reported'} to {end ?? 'end not reported'} (end exclusive).
          {kpis.observation.coverage != null ? ` Coverage: ${fraction(kpis.observation.coverage)}.` : ''}
          {` Left truncation: ${kpis.observation.left_truncation.replaceAll('_', ' ')}.`}
        </p>
        {kpis.limitations.length > 0 && <ul className="bi-limitations">{kpis.limitations.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}</ul>}
        {kpis.unavailable_reason && <p className="bi-footnote">{kpis.unavailable_reason}</p>}
      </> : <SectionStatus title="Business KPIs" state={statisticsState} reasons={statisticsReasons} fallback="Business KPI fields are not present in this saved result." />}
      {monetary?.status === 'unavailable' && <SectionStatus
        title="Monetary metrics"
        state={monetary.status}
        reasons={[...monetary.limitations, ...(monetary.unavailable_reason ? [monetary.unavailable_reason] : [])]}
        fallback={reasonFor(monetary, 'The backend did not release monetary metrics for this result.')}
      />}
      {monetary?.status === 'partial' && monetary.unavailable_reason && <p className="bi-footnote">{monetary.unavailable_reason}</p>}
    </section>

    <section className="bi-section" aria-labelledby="bi-growth-heading">
      <h3 id="bi-growth-heading">Customer growth</h3>
      <p>Monthly newly observed, returning, and active customer counts from saved trend records.</p>
      {statisticsLoading || statisticsError || !statistics ? <SectionStatus title="Customer growth" state={statisticsState} reasons={statisticsReasons} fallback="Customer growth trends are not included in this saved result." loading={statisticsLoading} error={statisticsError} onRetry={onRetryStatistics} /> :
        <CustomerGrowth rows={customerTrends} state={statisticsState} reasons={statisticsReasons} />}
    </section>

    <section className="bi-section" aria-labelledby="bi-revenue-heading">
      <h3 id="bi-revenue-heading">Revenue intelligence</h3>
      <p>Revenue, growth, and concentration are shown separately for each currency returned by the backend.</p>
      {statisticsLoading || statisticsError || !statistics ? <SectionStatus title="Revenue intelligence" state={statisticsState} reasons={statisticsReasons} fallback="Revenue fields are not included in this saved result." loading={statisticsLoading} error={statisticsError} onRetry={onRetryStatistics} /> : <>
        {monetary?.status === 'unavailable' && <SectionStatus title="Revenue metrics" state={monetary.status} reasons={[...monetary.limitations, ...(monetary.unavailable_reason ? [monetary.unavailable_reason] : [])]} fallback={reasonFor(monetary, 'Comparable monetary data is not available.')} />}
        {revenueCurrencies.length > 0 && <div className="bi-currency-grid">{revenueCurrencies.map((code) => <RevenueByCurrency key={code} currency={code} rows={revenueTrends} />)}</div>}
        {revenueTrends.length === 0 && monetary?.status !== 'unavailable' && <SectionStatus title="Monthly revenue" state={monetary?.status ?? statisticsState} reasons={monetary?.limitations ?? statisticsReasons} fallback="Monthly revenue trends are not included in this saved result." />}
        {concentration?.status === 'unavailable' ? <SectionStatus title="Customer revenue concentration" state={concentration.status} reasons={[...concentration.limitations, ...(concentration.unavailable_reason ? [concentration.unavailable_reason] : [])]} fallback={reasonFor(concentration, 'Customer concentration was not released.')} /> :
          concentration?.by_currency.length ? <div className="bi-metrics">{concentration.by_currency.map((item) => item.status === 'unavailable' ? <MetricCard key={item.currency} label={`Top-decile share (${item.currency})`} value={item.unavailable_reason ?? 'Not available'} /> : <MetricCard
          key={item.currency}
          label={`Top ${count(item.top_customer_count)} customers’ revenue share (${item.currency})`}
          value={item.contribution_percentage == null ? item.unavailable_reason ?? 'Not available' : percentage(item.contribution_percentage)}
            detail={`${currencyAmount(item.top_customer_gross_revenue, item.currency)} of ${currencyAmount(item.total_comparable_gross_revenue, item.currency)} · ${fraction(item.monetary_coverage)} coverage`}
          />)}</div> : <SectionStatus title="Customer revenue concentration" state={concentration?.status ?? statisticsState} reasons={concentration?.limitations ?? statisticsReasons} fallback="Concentration fields are not present in this saved result." />}
      </>}
    </section>

    <section className="bi-section" aria-labelledby="bi-segments-heading">
      <h3 id="bi-segments-heading">Segment revenue contribution</h3>
      <p>Saved segment totals are reported in their returned currency; unassigned customers remain separate.</p>
      {segmentationLoading || segmentationError || !segmentation ? <SectionStatus
        title="Segment revenue contribution"
        state={segmentationState}
        reasons={segmentationReasons}
        fallback="No saved segment-revenue fields are available for this result."
        loading={segmentationLoading}
        error={segmentationError}
        onRetry={onRetrySegmentation}
      /> : contribution?.status === 'unavailable' ? <SectionStatus
        title="Segment revenue contribution"
        state={contribution.status}
        reasons={[...contribution.limitations, ...(contribution.unavailable_reason ? [contribution.unavailable_reason] : [])]}
        fallback={reasonFor(contribution, 'The backend marked segment revenue contribution unavailable.')}
      /> : contribution ? <>
        <p className="bi-footnote">Currency: {contribution.currency ?? 'not reported'} · assignment coverage: {fraction(contribution.assignment_coverage)} · assigned customers: {count(contribution.assigned_customer_count)} · unassigned: {count(contribution.unassigned_customer_count)}</p>
        <div className="bi-table-wrap" role="region" aria-label="Revenue contribution by segment" tabIndex={0}>
          <table className="bi-table">
            <thead><tr><th>Segment</th><th>Customers</th><th>Revenue</th><th>Revenue share</th><th>Monetary coverage</th></tr></thead>
            <tbody>{[...contribution.segments, ...(contribution.unassigned ? [contribution.unassigned] : [])].map((item, index) => <tr key={`${item.segment_id ?? item.label}-${index}`}>
              <th scope="row">{item.label}</th>
              <td>{count(item.customer_count)}</td>
              <td>{contribution.currency ? currencyAmount(item.gross_purchase_revenue, contribution.currency) : 'Not available'}</td>
              <td>{percentage(item.revenue_contribution_percentage)}</td>
              <td>{fraction(item.monetary_coverage)}</td>
            </tr>)}</tbody>
          </table>
        </div>
        {contribution.limitations.length > 0 && <ul className="bi-limitations">{contribution.limitations.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}</ul>}
      </> : <SectionStatus title="Segment revenue contribution" state={segmentationState} reasons={segmentationReasons} fallback="Segment revenue fields are not present in this saved result." />}
    </section>

    <section className="bi-section" aria-labelledby="bi-observations-heading">
      <h3 id="bi-observations-heading">Backend business observations</h3>
      {observations.length
        ? <ul className="bi-observations">{observations.map((item, index) => <li key={`${index}-${item.statement}`}>{item.statement}{item.limitations.length > 0 && <small> {item.limitations.join(' ')}</small>}</li>)}</ul>
        : <p className="bi-footnote">No business observations were returned for this saved result.</p>}
    </section>
  </section>;
}
