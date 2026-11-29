import { FormEvent, useState } from 'react';
import {
  useGetPhase10CustomerResults,
  useGetPhase10Result,
  useGetPhase10Section,
  useListPhase10Results,
} from '@workspace/api-client-react';
import type { Phase10CustomerResultsRequest, Phase10ResultListItem } from '@workspace/api-client-react';
import { ArrowDownRight, ArrowRight, Check, CircleAlert, Clock3, LockKeyhole, Search, ShieldCheck } from 'lucide-react';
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

const INTERNAL_REFERENCE_KEY = /artifact|storage|object.?key|signed.?url|path|uri|sha.?256|digest|signature|locator|workspace.?key|lineage.?key|result.?id/i;

function asText(value: unknown) {
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return String(value);
  return '';
}

function dateLabel(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date);
}

function sectionName(value: Record<string, unknown>) {
  for (const key of ['module', 'section', 'name', 'key', 'title']) {
    const candidate = value[key];
    if (typeof candidate === 'string' && candidate.trim()) return candidate.trim();
  }
  return '';
}

function textList(value: unknown) {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is string => typeof item === 'string' && item.trim().length > 0);
}

function numericValue(value: unknown) {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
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

function ResultCard({ result, selected, onSelect }: { result: Phase10ResultListItem; selected: boolean; onSelect: () => void }) {
  return <button type="button" className={`ci-result-card${selected ? ' selected' : ''}`} onClick={onSelect} aria-pressed={selected}>
    <span className="ci-result-card-top"><ResultStatus status={result.status} /><span className="ci-result-date">{dateLabel(result.created_at)}</span></span>
    <strong>{result.dataset_version}</strong>
    <span className="ci-result-meta">Cutoff {result.cutoff} <span aria-hidden="true">·</span> Contract {result.contract_version}</span>
    <span className="ci-result-card-bottom"><span>{result.model_id || 'Model not specified'}</span><span>{Object.values(result.section_artifact_counts ?? {}).reduce((sum, count) => sum + count, 0)} section artifacts</span></span>
  </button>;
}

export default function CustomerDashboard() {
  const resultsQuery = useListPhase10Results({ enabled: true });
  const results = resultsQuery.data?.results ?? [];
  const [selectedId, setSelectedId] = useState('');
  const activeId = results.some((result) => result.id === selectedId) ? selectedId : results[0]?.id ?? '';
  const summaryQuery = useGetPhase10Result(activeId, { enabled: Boolean(activeId) });
  const summary = summaryQuery.data;
  const [activeBusinessSectionId, setActiveBusinessSectionId] = useState('executive-overview');
  const activeDefinition = BUSINESS_SECTION_DEFINITIONS.find((item) => item.id === activeBusinessSectionId);
  const selectedModule = activeDefinition?.module ?? '';
  const moduleResult = summary?.sections.find((entry) => sectionName(entry) === selectedModule);
  const insightsResult = activeBusinessSectionId === 'executive-overview'
    ? summary?.sections.find((entry) => sectionName(entry) === 'insights')
    : undefined;
  const sectionQuery = useGetPhase10Section(activeId, selectedModule, {
    enabled: Boolean(activeId && selectedModule && moduleResult),
  });
  const insightsQuery = useGetPhase10Section(activeId, 'insights', {
    enabled: Boolean(activeId && activeBusinessSectionId === 'executive-overview' && insightsResult),
  });
  const customerLookup = useGetPhase10CustomerResults(activeId);
  const [output, setOutput] = useState<Phase10CustomerResultsRequest['output']>('purchase_probability');
  const [horizon, setHorizon] = useState('30');
  const [currency, setCurrency] = useState('');
  const [customerIds, setCustomerIds] = useState('');
  const [lookupError, setLookupError] = useState('');
  const [lookupNotice, setLookupNotice] = useState('');
  const [lastRequest, setLastRequest] = useState<Phase10CustomerResultsRequest | null>(null);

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
    setLastRequest(payload);
    customerLookup.mutate(payload, {
      onSuccess: () => setLookupNotice('Lookup completed. Returned rows are shown below; access is determined by the server.'),
      onError: () => setLookupError('This lookup could not be completed. The server may have denied access or the requested results may be unavailable. No customer authorization is implied.'),
    });
  };

  const lookupPage = customerLookup.data;
  const requestNextPage = () => {
    if (!lastRequest || !lookupPage?.continuation || customerLookup.isPending) return;
    setLookupError('');
    setLookupNotice('');
    customerLookup.mutate({ ...lastRequest, continuation: lookupPage.continuation }, {
      onSuccess: () => setLookupNotice('Next page loaded. Access remains determined by the server.'),
      onError: () => setLookupError('The next page could not be loaded. No customer authorization is implied.'),
    });
  };
  const chosenOutput = OUTPUTS.find((item) => item.value === output);
  const businessSections = BUSINESS_SECTION_DEFINITIONS.map((definition) => {
    const sectionModuleResult = summary?.sections.find((entry) => sectionName(entry) === definition.module);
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

    <div className="ci-main-grid">
      <section className="ci-panel ci-results-panel" aria-labelledby="ci-results-heading">
        <div className="ci-panel-head">
          <div><div className="ci-overline">RESULT REGISTER</div><h2 id="ci-results-heading">Available runs</h2></div>
          {!resultsQuery.isLoading && !listFailed && <span className="ci-count">{results.length} {results.length === 1 ? 'run' : 'runs'}</span>}
        </div>
        {resultsQuery.isLoading ? <div className="ci-result-skeletons" aria-label="Loading Phase 10 results"><span /><span /><span /></div> :
          listFailed ? <div className="ci-state ci-state-error" role="alert"><CircleAlert size={19} /><div><strong>Result register unavailable</strong><p>Results could not be loaded. Try again without leaving this workspace.</p><button type="button" className="ci-inline-button" onClick={() => void resultsQuery.refetch()}>Retry loading</button></div></div> :
            results.length ? <div className="ci-result-list">{results.map((result) => <ResultCard key={result.id} result={result} selected={activeId === result.id} onSelect={() => { customerLookup.reset(); setSelectedId(result.id); setLastRequest(null); setLookupNotice(''); setLookupError(''); }} />)}</div> :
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
                  <div><span>Dataset version</span><strong>{summary.dataset_version}</strong></div>
                  <div><span>Cutoff</span><strong>{summary.cutoff}</strong></div>
                  <div><span>Contract version</span><strong>{summary.contract_version}</strong></div>
                  <div><span>Model ID</span><strong>{summary.model_id || 'Not specified'}</strong></div>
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
            <button type="submit" className="ci-submit" disabled={customerLookup.isPending || !activeId}>{customerLookup.isPending ? 'Requesting rows…' : 'Request customer rows'}<ArrowDownRight size={16} /></button>
          </div>
          {lookupError && <div className="ci-lookup-feedback error" role="alert"><CircleAlert size={16} /><span>{lookupError}</span></div>}
          {lookupNotice && !customerLookup.isPending && <div className="ci-lookup-feedback success" role="status"><Check size={16} /><span>{lookupNotice}</span></div>}
        </form>}
      {customerLookup.isError && !lookupError && <div className="ci-lookup-feedback error" role="alert"><CircleAlert size={16} /><span>The lookup failed. No customer authorization is implied.</span></div>}
      {lookupPage && <div className="ci-lookup-results">
        <div className="ci-lookup-results-head"><div><div className="ci-overline">LOOKUP RESPONSE</div><h3>Returned rows</h3></div><span>{lookupPage.page_delivered} delivered</span></div>
        <div className="ci-lookup-summary">
          <div><span>Requested after filtering</span><strong>{lookupPage.filtered_requested ?? 'Not provided'}</strong></div>
          <div><span>Total population</span><strong>{lookupPage.total_population ?? 'Not provided'}</strong></div>
          <div><span>Delivered on this page</span><strong>{lookupPage.page_delivered}</strong></div>
          <div><span>Overall availability</span><strong>{pretty(lookupPage.overall_availability)}</strong></div>
        </div>
        {lookupPage.rows.length ? <div className="ci-table-wrap" role="region" aria-label="Customer result rows; scroll horizontally to view all columns" tabIndex={0}>
          <table><thead><tr><th>Customer ID</th><th>Output</th><th>Horizon</th><th>Currency</th><th>Estimand</th><th>Value</th><th>Limitations</th></tr></thead>
            <tbody>{lookupPage.rows.map((row, index) => <tr key={`${row.customer_id}-${row.output}-${index}`}>
              <td className="ci-customer-id">{row.customer_id}</td><td>{OUTPUTS.find((item) => item.value === row.output)?.label ?? row.output}</td><td>{row.horizon_days} days</td><td>{row.currency || '—'}</td><td>{row.estimand}</td><td className="ci-value-cell">{pretty(row.value)}</td><td>{row.limitations?.length ? row.limitations.join('; ') : 'None reported'}</td>
            </tr>)}</tbody>
          </table>
        </div> : <div className="ci-inline-state">The request returned no customer rows. This does not indicate whether any customer ID is authorized.</div>}
        {lookupPage.continuation && <div className="ci-continuation-row"><div className="ci-continuation-note"><Clock3 size={14} /> More results are available. They load only when requested.</div><button type="button" className="ci-next-page" onClick={requestNextPage} disabled={!lastRequest || customerLookup.isPending}>{customerLookup.isPending ? 'Loading next page…' : 'Load next page'}<ArrowRight size={14} /></button></div>}
        <p className="ci-response-foot">Internal artifact references are withheld. The customer access decision remains server-enforced.</p>
      </div>}
    </section>
    <footer className="ci-footer"><span>OELP · Controlled customer intelligence</span><span>Private results are separate from the public historical research demo.</span></footer>
  </main>;
}
