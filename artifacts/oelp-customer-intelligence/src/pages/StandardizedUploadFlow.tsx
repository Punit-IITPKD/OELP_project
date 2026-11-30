import { useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import {
  CheckCircle2, CircleAlert, Clock3, FileUp, LoaderCircle, ShieldCheck,
} from 'lucide-react';
import {
  customFetch, getGetPlatformJobQueryKey, getGetIngestionWorkflowQueryKey,
  getGetPlatformSessionQueryKey, useGetPlatformJob, useGetIngestionWorkflow,
  useGetPlatformSession,
} from '@workspace/api-client-react';
import type { PlatformSessionResponse } from '@workspace/api-client-react';
import { PageHeading, Panel } from '../components/app-shared';

const UPLOAD_URL = '/api/platform/phase10/standardized-upload';
const MAX_FILE_BYTES = 20_000_000;
const STORAGE_PREFIX = 'oelp.standardized-upload.v1:';
const REQUIRED_COLUMNS = ['CustomerID', 'TransactionID', 'PurchaseDate'];
const CONDITIONAL_COLUMNS = [
  'TransactionType', 'Amount', 'Currency', 'RelatedTransactionID', 'AvailableAt',
];

type CapabilityStatus = 'available' | 'partial' | 'unavailable' | 'processing' | 'failed' | 'requires_input';
type Capability = {
  module: string;
  status: CapabilityStatus;
  reason_code: string | null;
  reason: string | null;
  missing_requirements: string[];
  eligible_customers: number | null;
  total_customers: number | null;
};
type Validation = {
  accepted_rows: number;
  rejected_rows: number;
  quarantined_rows: number;
  duplicate_rows_removed: number;
  warnings: Array<{ code: string; message: string; affected_rows: number | null }>;
};
type UploadReceipt = {
  workspace_id: string;
  upload_id: string;
  workflow_id: string;
  dataset_id: string;
  job_id: string;
  result_id: string | null;
  status: 'processing' | 'completed' | 'failed';
  validation: Validation;
  capabilities: Capability[];
};
type UploadMetadata = {
  source_timezone?: string;
  purchase_only?: boolean;
  refunds_unsigned?: boolean;
  immediate_availability_confirmed?: boolean;
  coverage?: {
    observed: { start: string; end_exclusive: string };
    timezone_evidence: string;
    boundary_source: 'user_confirmed';
    gaps: Array<{ start: string; end_exclusive: string }>;
    left_truncation: 'possible' | 'known' | 'excluded_by_design';
    right_censoring: 'possible' | 'known' | 'excluded_by_design';
  };
};
type ValidationError = {
  code: string;
  message: string;
  missing_requirements: string[];
  validation?: Validation;
};
type WorkflowView = {
  status?: string;
  progress_stage?: string | null;
  result_id?: string | null;
  error_code?: string | null;
  [key: string]: unknown;
};
type CoverageState = 'possible' | 'known' | 'excluded_by_design';

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function parseUploadError(error: unknown): ValidationError {
  const data = isRecord(error) && isRecord(error.data) ? error.data : {};
  const detail = isRecord(data.detail) ? data.detail : {};
  return {
    code: typeof detail.code === 'string' ? detail.code : 'UPLOAD_FAILED',
    message: typeof detail.message === 'string'
      ? detail.message
      : typeof data.detail === 'string'
        ? data.detail
        : error instanceof Error ? error.message : 'The upload could not be completed.',
    missing_requirements: Array.isArray(detail.missing_requirements)
      ? detail.missing_requirements.filter((item): item is string => typeof item === 'string')
      : [],
    validation: isRecord(detail.validation) ? detail.validation as unknown as Validation : undefined,
  };
}

function storageKey(workspaceId: string) {
  return `${STORAGE_PREFIX}${workspaceId}`;
}

function readStoredReceipt(workspaceId: string): UploadReceipt | null {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(storageKey(workspaceId)) ?? 'null');
    if (!isRecord(parsed) || parsed.workspace_id !== workspaceId
      || typeof parsed.job_id !== 'string' || typeof parsed.workflow_id !== 'string'
      || !Array.isArray(parsed.capabilities)) return null;
    return parsed as unknown as UploadReceipt;
  } catch {
    return null;
  }
}

function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    available: 'Available',
    partial: 'Partially available',
    unavailable: 'Unavailable',
    processing: 'Processing',
    failed: 'Failed',
    requires_input: 'Needs more information',
    queued: 'Queued',
    running: 'Running',
    succeeded: 'Completed',
    completed: 'Completed',
    cancelled: 'Cancelled',
  };
  return labels[status] ?? status.replace(/[_-]+/g, ' ');
}

function moduleLabel(module: string): string {
  const labels: Record<string, string> = {
    statistics: 'Customer statistics',
    segmentation: 'Customer segmentation',
    retention: 'Retention and churn',
    revenue: 'Revenue and customer value',
    monetary_statistics: 'Revenue statistics',
    purchase_clock: 'Purchase likelihood',
    spending: 'Spending forecast',
    behavior_change: 'Behavior change',
    trajectory_fda: 'Retention trajectories',
    lifecycle: 'Customer lifecycle',
    cohorts: 'Cohort analysis',
  };
  return labels[module] ?? module.replace(/[_-]+/g, ' ').replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function requestedMetadata(error: ValidationError | null) {
  const requirements = error?.missing_requirements ?? [];
  const includes = (part: string) => requirements.some((item) => item.toLowerCase().includes(part));
  return {
    timezone: includes('source_timezone') || error?.code === 'SOURCE_TIMEZONE_REQUIRED',
    purchaseOnly: includes('purchase_only') && !requirements.some((item) => item === 'TransactionType'),
    refundsUnsigned: includes('refunds_unsigned'),
    immediateAvailability: includes('immediate_availability_confirmed')
      || error?.code === 'EVENT_AVAILABILITY_REQUIRED',
    coverage: includes('coverage') || error?.code === 'NO_VISIBLE_PURCHASES',
  };
}

function hasOffset(value: string) {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})$/i.test(value.trim());
}

function count(value: number | null | undefined) {
  return value == null ? 'Not reported' : value.toLocaleString();
}

export default function StandardizedUploadFlow() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const sessionQuery = useGetPlatformSession({
    query: { queryKey: getGetPlatformSessionQueryKey(), enabled: true },
  });
  const session = sessionQuery.data as PlatformSessionResponse | undefined;
  const workspaceId = session?.active_workspace_id ?? null;
  const workspaceRef = useRef(workspaceId);
  const [hydratedWorkspace, setHydratedWorkspace] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<UploadReceipt | null>(null);
  const [restoredReceipt, setRestoredReceipt] = useState(false);
  const [openResultWhenReady, setOpenResultWhenReady] = useState(false);
  const navigatedToResult = useRef(false);
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState('');
  const [validationError, setValidationError] = useState<ValidationError | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [sourceTimezone, setSourceTimezone] = useState('');
  const [purchaseOnlyConfirmed, setPurchaseOnlyConfirmed] = useState(false);
  const [refundsUnsignedConfirmed, setRefundsUnsignedConfirmed] = useState(false);
  const [immediateAvailabilityConfirmed, setImmediateAvailabilityConfirmed] = useState(false);
  const [coverageStart, setCoverageStart] = useState('');
  const [coverageEnd, setCoverageEnd] = useState('');
  const [coverageZoneConfirmed, setCoverageZoneConfirmed] = useState(false);
  const [noCoverageGapsConfirmed, setNoCoverageGapsConfirmed] = useState(false);
  const [leftTruncation, setLeftTruncation] = useState<CoverageState | ''>('');
  const [rightCensoring, setRightCensoring] = useState<CoverageState | ''>('');

  workspaceRef.current = workspaceId;

  useEffect(() => {
    workspaceRef.current = workspaceId;
    if (!workspaceId) {
      setReceipt(null);
      setHydratedWorkspace(null);
      return;
    }
    setFile(null);
    setFileError('');
    setValidationError(null);
    setSourceTimezone('');
    setPurchaseOnlyConfirmed(false);
    setRefundsUnsignedConfirmed(false);
    setImmediateAvailabilityConfirmed(false);
    setCoverageStart('');
    setCoverageEnd('');
    setCoverageZoneConfirmed(false);
    setNoCoverageGapsConfirmed(false);
    setLeftTruncation('');
    setRightCensoring('');
    setOpenResultWhenReady(false);
    navigatedToResult.current = false;
    const stored = readStoredReceipt(workspaceId);
    setReceipt(stored);
    setRestoredReceipt(Boolean(stored));
    setHydratedWorkspace(workspaceId);
  }, [workspaceId]);

  const jobId = receipt?.workspace_id === workspaceId ? receipt.job_id : '';
  const workflowId = receipt?.workspace_id === workspaceId ? receipt.workflow_id : '';
  const jobQuery = useGetPlatformJob(jobId, {
    query: {
      enabled: Boolean(jobId),
      refetchInterval: (query) => {
        const status = query.state.data?.status;
        return status && ['succeeded', 'failed', 'cancelled'].includes(status) ? false : 1500;
      },
    },
  });
  const workflowQuery = useGetIngestionWorkflow(workflowId, {
    query: {
      enabled: Boolean(workflowId),
      refetchInterval: (query) => {
        const data = query.state.data as WorkflowView | undefined;
        return data?.result_id || ['failed', 'cancelled'].includes(data?.status ?? '') ? false : 1500;
      },
    },
  });
  const workflow = workflowQuery.data as WorkflowView | undefined;

  useEffect(() => {
    if (!workspaceId || !receipt || receipt.workspace_id !== workspaceId) return;
    const jobStatus = jobQuery.data?.status;
    const latestWorkflow = workflowQuery.data as WorkflowView | undefined;
    const resultId = latestWorkflow?.result_id || receipt.result_id;
    const failed = ['failed', 'cancelled'].includes(jobStatus ?? '')
      || ['failed', 'cancelled'].includes(latestWorkflow?.status ?? '');
    const completed = Boolean(resultId) || jobStatus === 'succeeded'
      || ['completed', 'succeeded'].includes(latestWorkflow?.status ?? '');
    const nextStatus: UploadReceipt['status'] = failed ? 'failed' : completed ? 'completed' : 'processing';
    if (resultId !== receipt.result_id || nextStatus !== receipt.status) {
      setReceipt({ ...receipt, result_id: resultId ?? null, status: nextStatus });
    }
  }, [jobQuery.data?.status, receipt, workflowQuery.data, workspaceId]);

  useEffect(() => {
    if (!workspaceId || !receipt || receipt.workspace_id !== workspaceId) return;
    try {
      localStorage.setItem(storageKey(workspaceId), JSON.stringify(receipt));
    } catch {
      // The result remains available in the current session if browser storage is disabled.
    }
  }, [receipt, workspaceId]);

  useEffect(() => {
    if (!openResultWhenReady || !receipt?.result_id || navigatedToResult.current) return;
    navigatedToResult.current = true;
    navigate(`/customer-dashboard?result=${encodeURIComponent(receipt.result_id)}`);
  }, [navigate, openResultWhenReady, receipt?.result_id]);

  useEffect(() => () => {
    if (jobId) void queryClient.cancelQueries({ queryKey: getGetPlatformJobQueryKey(jobId) });
    if (workflowId) void queryClient.cancelQueries({ queryKey: getGetIngestionWorkflowQueryKey(workflowId) });
  }, [jobId, queryClient, workflowId]);

  const requested = requestedMetadata(validationError);
  const coverageReady = hasOffset(coverageStart) && hasOffset(coverageEnd)
    && coverageZoneConfirmed && noCoverageGapsConfirmed && Boolean(leftTruncation) && Boolean(rightCensoring);
  const metadataReady = (!requested.timezone || Boolean(sourceTimezone.trim()))
    && (!requested.purchaseOnly || purchaseOnlyConfirmed)
    && (!requested.refundsUnsigned || refundsUnsignedConfirmed)
    && (!requested.immediateAvailability || immediateAvailabilityConfirmed)
    && (!requested.coverage || coverageReady);
  const unresolvedFileRequirements = useMemo(() => {
    if (!validationError) return [];
    const metadataTerms = ['source_timezone', 'purchase_only', 'refunds_unsigned', 'immediate_availability_confirmed', 'coverage'];
    return validationError.missing_requirements.filter((requirement) =>
      !metadataTerms.some((term) => requirement.toLowerCase().includes(term)),
    );
  }, [validationError]);
  const startDisabled = !file || !workspaceId || hydratedWorkspace !== workspaceId
    || submitting || !metadataReady || unresolvedFileRequirements.length > 0;

  const selectFile = (selected: File | null) => {
    setFileError('');
    setValidationError(null);
    if (!selected) return;
    if (!/\.(csv|xlsx)$/i.test(selected.name)) {
      setFile(null);
      setFileError('Choose a CSV or XLSX file.');
      return;
    }
    if (selected.size > MAX_FILE_BYTES) {
      setFile(null);
      setFileError('This file exceeds the 20 MB limit (20,000,000 bytes).');
      return;
    }
    setFile(selected);
    setSourceTimezone('');
    setPurchaseOnlyConfirmed(false);
    setRefundsUnsignedConfirmed(false);
    setImmediateAvailabilityConfirmed(false);
    setCoverageStart('');
    setCoverageEnd('');
    setCoverageZoneConfirmed(false);
    setNoCoverageGapsConfirmed(false);
    setLeftTruncation('');
    setRightCensoring('');
  };

  const buildMetadata = (): UploadMetadata => {
    const metadata: UploadMetadata = {};
    if (requested.timezone && sourceTimezone.trim()) metadata.source_timezone = sourceTimezone.trim();
    if (requested.purchaseOnly && purchaseOnlyConfirmed) metadata.purchase_only = true;
    if (requested.refundsUnsigned && refundsUnsignedConfirmed) metadata.refunds_unsigned = true;
    if (requested.immediateAvailability && immediateAvailabilityConfirmed) metadata.immediate_availability_confirmed = true;
    if (requested.coverage && coverageReady) {
      metadata.coverage = {
        observed: { start: coverageStart.trim(), end_exclusive: coverageEnd.trim() },
        timezone_evidence: 'user_confirmed',
        boundary_source: 'user_confirmed',
        gaps: [],
        left_truncation: leftTruncation as CoverageState,
        right_censoring: rightCensoring as CoverageState,
      };
    }
    return metadata;
  };

  const submit = async () => {
    if (!file || !workspaceId || startDisabled) return;
    const requestWorkspace = workspaceId;
    setSubmitting(true);
    setOpenResultWhenReady(false);
    navigatedToResult.current = false;
    setValidationError(null);
    setFileError('');
    try {
      const form = new FormData();
      form.append('file', file, file.name);
      const metadata = buildMetadata();
      if (Object.keys(metadata).length) form.append('metadata', JSON.stringify(metadata));
      const result = await customFetch<UploadReceipt>(UPLOAD_URL, {
        method: 'POST',
        body: form,
        responseType: 'json',
      });
      if (workspaceRef.current !== requestWorkspace || result.workspace_id !== requestWorkspace) return;
      setReceipt(result);
      setRestoredReceipt(false);
      setOpenResultWhenReady(true);
    } catch (error) {
      if (workspaceRef.current !== requestWorkspace) return;
      const parsed = parseUploadError(error);
      setValidationError(parsed);
      if (!parsed.missing_requirements.length) setFileError(parsed.message);
    } finally {
      if (workspaceRef.current === requestWorkspace) setSubmitting(false);
    }
  };

  const status = receipt?.status ?? 'processing';
  const stage = workflow?.progress_stage || jobQuery.data?.stage || '';
  const backendError = workflow?.error_code || jobQuery.data?.error_code || '';
  const reportValidation = validationError?.validation ?? receipt?.validation;

  return <div className="content">
    <PageHeading
      eyebrow="Private workspace · backend-validated"
      title="Ready-to-Analyze Data"
      description="Upload standardized event data. The server validates the source, starts eligible analysis, and saves results to this workspace."
    />

    <div className="grid two">
      <Panel title="Upload a transaction file" note="CSV or single-sheet XLSX · maximum 20 MB (20,000,000 bytes)">
        <label className="upload-drop" htmlFor="standardized-upload-file" style={{ display: 'block', cursor: 'pointer' }}>
          <FileUp size={25} />
          <div style={{ fontWeight: 700, color: '#38574b', fontSize: 13 }}>
            {file ? file.name : 'Choose a CSV or XLSX file'}
          </div>
          <div className="tiny" style={{ marginTop: 5 }}>
            {file ? `${(file.size / 1_000_000).toFixed(2)} MB · select another file to replace it` : 'Your file is sent only after you select Start Analysis.'}
          </div>
          <input
            id="standardized-upload-file"
            type="file"
            accept=".csv,.xlsx"
            style={{ display: 'none' }}
            data-testid="input-standardized-upload"
            onChange={(event) => selectFile(event.target.files?.[0] ?? null)}
          />
        </label>
        {fileError && <div className="error-box" role="alert" style={{ marginTop: 12 }}>{fileError}</div>}
        {sessionQuery.isLoading && <p className="tiny" role="status">Loading workspace…</p>}
        {!sessionQuery.isLoading && !workspaceId && <div className="empty-box" role="status">Select or create a dataset folder before uploading.</div>}
        <button
          className="button"
          type="button"
          disabled={startDisabled}
          onClick={() => void submit()}
          data-testid="button-start-analysis"
          style={{ marginTop: 14 }}
        >
          {submitting ? <><LoaderCircle size={16} /> Starting analysis…</> : 'Start Analysis'}
        </button>
      </Panel>

      <Panel title="Column requirements" note="Use these exact column names so the server can validate your event data.">
        <h3 className="field-label">Required</h3>
        <ul aria-label="Required columns">{REQUIRED_COLUMNS.map((column) => <li key={column}><code>{column}</code></li>)}</ul>
        <h3 className="field-label" style={{ marginTop: 14 }}>Conditional</h3>
        <ul aria-label="Conditional columns">{CONDITIONAL_COLUMNS.map((column) => <li key={column}><code>{column}</code></li>)}</ul>
        <p className="tiny" style={{ marginTop: 10 }}>
          Conditional fields support event meaning, money and currency reporting, reversals, or event-availability checks. The server will identify which outputs your data can support.
        </p>
      </Panel>
    </div>

    {validationError && <section aria-labelledby="upload-validation-heading" style={{ marginTop: 16 }}>
      <Panel title="Source information needed" note="The server rejected this attempt before creating an analysis. Correct the listed source details and retry.">
        <div className="error-box" role="alert">
          <strong id="upload-validation-heading">{validationError.code}</strong>
          <p style={{ margin: '6px 0 0' }}>{validationError.message}</p>
          {validationError.missing_requirements.length > 0 && <ul>
            {validationError.missing_requirements.map((item) => <li key={item}>{item}</li>)}
          </ul>}
        </div>
        {requested.timezone && <div style={{ marginTop: 14 }}>
          <label className="field-label" htmlFor="upload-source-timezone">Source timezone</label>
          <input className="input" id="upload-source-timezone" value={sourceTimezone} onChange={(event) => setSourceTimezone(event.target.value)} placeholder="Example: Asia/Kolkata" autoComplete="off" />
          <p className="tiny">Enter the IANA timezone used by offset-free dates in the source file.</p>
        </div>}
        {requested.purchaseOnly && <label className="tiny" style={{ display: 'block', marginTop: 14 }}>
          <input type="checkbox" checked={purchaseOnlyConfirmed} onChange={(event) => setPurchaseOnlyConfirmed(event.target.checked)} />
          I confirm every row in this source is a purchase.
        </label>}
        {requested.refundsUnsigned && <label className="tiny" style={{ display: 'block', marginTop: 14 }}>
          <input type="checkbox" checked={refundsUnsignedConfirmed} onChange={(event) => setRefundsUnsignedConfirmed(event.target.checked)} />
          I confirm refunds are stored as unsigned positive amounts.
        </label>}
        {requested.immediateAvailability && <label className="tiny" style={{ display: 'block', marginTop: 14 }}>
          <input type="checkbox" checked={immediateAvailabilityConfirmed} onChange={(event) => setImmediateAvailabilityConfirmed(event.target.checked)} />
          I confirm each event was available to the business when it occurred.
        </label>}
        {requested.coverage && <div style={{ marginTop: 16 }}>
          <h3 className="field-label">Observed source coverage</h3>
          <p className="tiny">Enter source-confirmed ISO 8601 timestamps with timezone offsets. The end boundary is exclusive.</p>
          <div className="grid two">
            <div><label className="field-label" htmlFor="coverage-start">Coverage start</label><input className="input" id="coverage-start" value={coverageStart} onChange={(event) => setCoverageStart(event.target.value)} placeholder="2025-01-01T00:00:00+05:30" /></div>
            <div><label className="field-label" htmlFor="coverage-end">Coverage end (exclusive)</label><input className="input" id="coverage-end" value={coverageEnd} onChange={(event) => setCoverageEnd(event.target.value)} placeholder="2026-01-01T00:00:00+05:30" /></div>
          </div>
          <div className="grid two" style={{ marginTop: 12 }}>
            <div><label className="field-label" htmlFor="coverage-left-truncation">Earlier records</label><select className="select" id="coverage-left-truncation" value={leftTruncation} onChange={(event) => setLeftTruncation(event.target.value as typeof leftTruncation)}><option value="">Choose one</option><option value="possible">May be missing</option><option value="known">Known to be missing</option><option value="excluded_by_design">Excluded by design</option></select></div>
            <div><label className="field-label" htmlFor="coverage-right-censoring">Later records</label><select className="select" id="coverage-right-censoring" value={rightCensoring} onChange={(event) => setRightCensoring(event.target.value as typeof rightCensoring)}><option value="">Choose one</option><option value="possible">May be missing</option><option value="known">Known to be missing</option><option value="excluded_by_design">Excluded by design</option></select></div>
          </div>
          <label className="tiny" style={{ display: 'block', marginTop: 12 }}><input type="checkbox" checked={coverageZoneConfirmed} onChange={(event) => setCoverageZoneConfirmed(event.target.checked)} /> I verified these boundaries and their timezone against the source.</label>
          <label className="tiny" style={{ display: 'block', marginTop: 8 }}><input type="checkbox" checked={noCoverageGapsConfirmed} onChange={(event) => setNoCoverageGapsConfirmed(event.target.checked)} /> I confirm there are no known gaps within this coverage window.</label>
        </div>}
        {validationError.validation && <div className="grid two" style={{ marginTop: 12 }}>
          <div className="metric-label">Accepted rows <strong className="number">{count(validationError.validation.accepted_rows)}</strong></div>
          <div className="metric-label">Rejected rows <strong className="number">{count(validationError.validation.rejected_rows)}</strong></div>
          <div className="metric-label">Quarantined rows <strong className="number">{count(validationError.validation.quarantined_rows)}</strong></div>
          <div className="metric-label">Duplicates removed <strong className="number">{count(validationError.validation.duplicate_rows_removed)}</strong></div>
        </div>}
        {unresolvedFileRequirements.length > 0 && <p className="tiny" role="note" style={{ marginTop: 12 }}>
          Correct the source file for the listed column or row requirements, then select the corrected file to retry.
        </p>}
        <button className="button" type="button" disabled={startDisabled} onClick={() => void submit()} style={{ marginTop: 14 }}>
          {submitting ? 'Retrying…' : 'Retry with confirmed information'}
        </button>
      </Panel>
    </section>}

    {receipt && receipt.workspace_id === workspaceId && <section aria-labelledby="upload-status-heading" style={{ marginTop: 16 }}>
      <Panel title="Analysis status" note={restoredReceipt ? 'Restored from this workspace after reload. The original file is not stored in this browser.' : 'Status and capability information are returned by the backend.'}>
        <div className="filter-row" role="status" aria-live="polite">
          {status === 'processing' ? <Clock3 size={17} /> : status === 'completed' ? <CheckCircle2 size={17} /> : <CircleAlert size={17} />}
          <strong id="upload-status-heading">{statusLabel(status)}</strong>
          {stage && <span className="tiny">Stage: {statusLabel(stage)}</span>}
          {backendError && <span className="tiny">Backend error: {backendError}</span>}
        </div>
        {reportValidation && <div className="grid two" style={{ marginTop: 12 }}>
          <div className="metric-label">Accepted rows <strong className="number">{count(reportValidation.accepted_rows)}</strong></div>
          <div className="metric-label">Rejected rows <strong className="number">{count(reportValidation.rejected_rows)}</strong></div>
          <div className="metric-label">Quarantined rows <strong className="number">{count(reportValidation.quarantined_rows)}</strong></div>
          <div className="metric-label">Duplicates removed <strong className="number">{count(reportValidation.duplicate_rows_removed)}</strong></div>
        </div>}
        {receipt.validation.warnings.length > 0 && <ul aria-label="Backend validation warnings" style={{ marginTop: 12 }}>
          {receipt.validation.warnings.map((warning, index) => <li key={`${warning.code}-${index}`}>{warning.message}{warning.affected_rows == null ? '' : ` (${warning.affected_rows.toLocaleString()} rows)`}</li>)}
        </ul>}
        <h3 className="field-label" style={{ marginTop: 18 }}>Analysis availability</h3>
        <div className="grid two">
          {receipt.capabilities.map((capability) => <div className="empty-box" key={capability.module}>
            <div className="metric-label"><strong>{moduleLabel(capability.module)}</strong><span>{statusLabel(capability.status)}</span></div>
            {capability.reason && <p className="tiny">{capability.reason}</p>}
            <p className="tiny">Eligible customers: {count(capability.eligible_customers)} · total customers: {count(capability.total_customers)}</p>
            {capability.missing_requirements.length > 0 && <p className="tiny">Needed: {capability.missing_requirements.join(', ')}</p>}
          </div>)}
        </div>
        {receipt.result_id
          ? <button className="button secondary" type="button" onClick={() => navigate(`/customer-dashboard?result=${encodeURIComponent(receipt.result_id!)}`)} style={{ marginTop: 16 }}>Open saved analysis</button>
          : status === 'processing'
            ? <p className="tiny" role="status" style={{ marginTop: 12 }}>Checking the job and ingestion workflow for progress and the saved result.</p>
            : status === 'failed'
              ? <div className="error-box" role="alert" style={{ marginTop: 12 }}>The backend reported a failed run. Your upload is retained in this workspace. Choose the corrected file to start a new attempt.</div>
              : null}
      </Panel>
    </section>}

    <div className="historical-banner" style={{ marginTop: 16 }}>
      <ShieldCheck size={15} />
      <span><strong>No source assumptions are pre-confirmed.</strong> Additional metadata is requested only when backend validation identifies it as required. Unavailable outputs remain unavailable, not zero.</span>
    </div>
  </div>;
}
