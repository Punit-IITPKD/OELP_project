import { FormEvent, useMemo, useState } from 'react';
import {
  useGetPhase10CustomerResults,
  useGetPhase10Result,
  useGetPhase10Section,
  useListPhase10Results,
} from '@workspace/api-client-react';
import type { Phase10CustomerResultsRequest, Phase10ResultListItem } from '@workspace/api-client-react';
import { ArrowDownRight, ArrowRight, Check, ChevronDown, CircleAlert, Clock3, LockKeyhole, Search, ShieldCheck } from 'lucide-react';
import BusinessSectionsPanel from './BusinessSectionsPanel';

const BUSINESS_SECTION_DEFINITIONS = [
  { id: 'executive-overview', label: 'Executive overview', module: 'statistics', limitation: 'A dedicated executive summary view is not implemented yet.' },
  { id: 'data-quality', label: 'Data quality and readiness', module: 'statistics', limitation: 'A dedicated quality and readiness panel is not implemented yet.' },
  { id: 'segmentation', label: 'Adaptive RF/RFM segmentation', module: 'segmentation', limitation: '' },
  { id: 'customer-directory', label: 'Customer directory', module: 'segmentation', limitation: 'A governed customer directory and profile endpoint are not implemented yet.' },
  { id: 'stochastic-retention', label: 'Stochastic retention', module: 'retention', limitation: 'The hosted workflow does not yet request or deliver this module.' },
  { id: 'purchase-clock', label: 'Personalized Purchase Clock', module: 'forecasts', limitation: 'Forecast modules remain blocked in the hosted workflow.' },
  { id: 'purchase-forecasting', label: 'Purchase forecasting', module: 'forecasts', limitation: 'Forecast modules remain blocked in the hosted workflow.' },
  { id: 'purchase-value', label: 'Purchase value', module: 'forecasts', limitation: 'Forecast modules remain blocked in the hosted workflow.' },
  { id: 'behavioral-change', label: 'Behavioral change', module: 'behavior', limitation: 'The hosted workflow does not yet request or deliver this module.' },
  { id: 'prediction-reliability', label: 'Prediction reliability', module: 'reliability', limitation: 'The hosted workflow does not yet request or deliver this module.' },
  { id: 'explainable-predictions', label: 'Explainable predictions', module: 'explainability', limitation: 'The hosted workflow does not yet request or deliver this module.' },
  { id: 'revenue-exposure', label: 'Revenue exposure', module: 'exposure', limitation: 'The hosted workflow does not yet request or deliver this module.' },
  { id: 'retention-planning', label: 'Retention planning', module: 'retention', limitation: 'The hosted workflow does not yet request or deliver this module.' },
  { id: 'customer-trajectories', label: 'Customer trajectories', module: 'trajectories', limitation: 'The hosted workflow does not yet request or deliver this module.' },
  { id: 'functional-data-analysis', label: 'Functional Data Analysis', module: 'functional', limitation: 'The hosted workflow does not yet request or deliver this module.' },
  { id: 'trajectory-clustering', label: 'Trajectory clustering', module: 'functional', limitation: 'The hosted workflow does not yet request or deliver this module.' },
  { id: 'customer-lifecycle', label: 'Customer lifecycle', module: 'lifecycle', limitation: 'The hosted workflow does not yet request or deliver this module.' },
  { id: 'cohort-retention', label: 'Cohort retention', module: 'cohorts', limitation: 'The hosted workflow does not yet request or deliver this module.' },
  { id: 'dataset-drift', label: 'Dataset comparison and drift', module: 'drift', limitation: 'The hosted workflow does not yet request or deliver this module.' },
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

function pretty(value: unknown) {
  if (value === null || value === undefined) return 'Not provided';
  if (typeof value === 'string') return value;
  const redact = (input: unknown): unknown => {
    if (Array.isArray(input)) return input.map(redact);
    if (input && typeof input === 'object') {
      return Object.fromEntries(Object.entries(input as Record<string, unknown>)
        .filter(([key]) => !/artifact|storage|object.?key|signed.?url|path|uri/i.test(key))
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
  const sectionOptions = useMemo(() => {
    const entries = summary?.sections ?? [];
    return entries.map(sectionName).filter((name, index, all) => name && all.indexOf(name) === index);
  }, [summary?.sections]);
  const [activeSection, setActiveSection] = useState('');
  const selectedSection = sectionOptions.includes(activeSection) ? activeSection : sectionOptions[0] ?? '';
  const sectionQuery = useGetPhase10Section(activeId, selectedSection, { enabled: Boolean(activeId && selectedSection) });
  const [activeBusinessSectionId, setActiveBusinessSectionId] = useState('executive-overview');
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
    const moduleResult = summary?.sections.find((entry) => sectionName(entry as Record<string, unknown>) === definition.module) as Record<string, unknown> | undefined;
    const reasons = [
      ...(Array.isArray(moduleResult?.reasons) ? moduleResult.reasons : []),
      ...(Array.isArray(moduleResult?.limitations) ? moduleResult.limitations : []),
      ...(Array.isArray(moduleResult?.additional_data) ? moduleResult.additional_data : []),
    ].filter((item): item is string => typeof item === 'string');
    return {
      ...definition,
      state: typeof moduleResult?.state === 'string' ? moduleResult.state : summary ? 'NOT_IN_SAVED_RESULT' : null,
      reasons,
    };
  });
  const segmentPayload = selectedSection === 'segmentation' && sectionQuery.data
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
      onSelectSection={(id) => {
        setActiveBusinessSectionId(id);
        const definition = BUSINESS_SECTION_DEFINITIONS.find((item) => item.id === id);
        if (definition && sectionOptions.includes(definition.module)) setActiveSection(definition.module);
      }}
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
            results.length ? <div className="ci-result-list">{results.map((result) => <ResultCard key={result.id} result={result} selected={activeId === result.id} onSelect={() => { customerLookup.reset(); setSelectedId(result.id); setActiveSection(''); setLastRequest(null); setLookupNotice(''); setLookupError(''); }} />)}</div> :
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
                  <div className="ci-section-head"><span>Authorized result sections</span><span>{sectionOptions.length} available</span></div>
                  {sectionOptions.length ? <>
                    <label className="ci-select-wrap" htmlFor="ci-section"><span className="sr-only">Select a result section</span><select id="ci-section" value={selectedSection} onChange={(event) => setActiveSection(event.target.value)}>{sectionOptions.map((section) => <option key={section} value={section}>{section}</option>)}</select><ChevronDown size={15} /></label>
                     {sectionQuery.isLoading ? <div className="ci-section-skeleton" aria-label="Loading selected section" /> :
                      sectionQuery.isError ? <div className="ci-inline-state error" role="alert"><CircleAlert size={15} /><span>Section data is unavailable for this record. It may not be authorized or persisted.</span><button type="button" onClick={() => void sectionQuery.refetch()}>Retry</button></div> :
                         sectionQuery.data ? <details className="ci-diagnostic-details"><summary>Technical result details</summary><pre className="ci-section-data">{pretty(sectionQuery.data)}</pre></details> : <div className="ci-inline-state">No section data was returned.</div>}
                  </> : <div className="ci-inline-state">No named sections are listed in this run.</div>}
                </div>
                <div className="ci-availability">
                  <div className="ci-section-head"><span>Availability information</span><span>{summary.availability?.length ?? 0} entries</span></div>
                  {summary.availability?.length ? <ul>{summary.availability.map((item, index) => <li key={index}>{Object.entries(item).filter(([key]) => !/artifact|storage|key|path|uri/i.test(key)).map(([key, value]) => <span key={key}><b>{key.replaceAll('_', ' ')}</b> {asText(value) || pretty(value)}</span>)}</li>)}</ul> : <p className="ci-no-data">No availability details were returned for this run.</p>}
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
