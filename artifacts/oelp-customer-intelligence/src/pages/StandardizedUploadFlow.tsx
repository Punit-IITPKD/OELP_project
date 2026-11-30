import { useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import {
  FileUp, LoaderCircle,
} from 'lucide-react';
import {
  customFetch, getGetPlatformJobQueryKey, getGetIngestionWorkflowQueryKey,
  getGetPlatformSessionQueryKey, useGetPlatformJob, useGetIngestionWorkflow,
  useGetPlatformSession,
} from '@workspace/api-client-react';
import type { PlatformSessionResponse } from '@workspace/api-client-react';
import { Panel } from '../components/app-shared';

const UPLOAD_URL = '/api/platform/phase10/standardized-upload';
const MAX_FILE_BYTES = 60_000_000;
const STORAGE_PREFIX = 'oelp.standardized-upload.v1:';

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

function requestedMetadata(error: ValidationError | null) {
  const requirements = error?.missing_requirements ?? [];
  const includes = (part: string) => requirements.some((item) => item.toLowerCase().includes(part));
  return {
    timezone: includes('source_timezone') || error?.code === 'SOURCE_TIMEZONE_REQUIRED',
    purchaseOnly: includes('purchase_only') && !requirements.some((item) => item === 'TransactionType'),
    refundsUnsigned: includes('refunds_unsigned'),
    coverage: includes('coverage') || error?.code === 'NO_VISIBLE_PURCHASES',
  };
}

function hasOffset(value: string) {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})$/i.test(value.trim());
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
  const [completePurchaseHistory, setCompletePurchaseHistory] = useState(false);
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
    setCompletePurchaseHistory(false);
    setCoverageStart('');
    setCoverageEnd('');
    setCoverageZoneConfirmed(false);
    setNoCoverageGapsConfirmed(false);
    setLeftTruncation('');
    setRightCensoring('');
    navigatedToResult.current = false;
    const stored = readStoredReceipt(workspaceId);
    setOpenResultWhenReady(stored?.status === 'processing');
    setReceipt(stored);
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
  const needsConfirmation = validationError?.code === 'LIMITED_ANALYSIS_CONFIRMATION_REQUIRED';
  const canConfirmTiming = needsConfirmation && validationError.missing_requirements.some((item) => item.startsWith('AvailableAt '));
  const coverageReady = hasOffset(coverageStart) && hasOffset(coverageEnd)
    && coverageZoneConfirmed && noCoverageGapsConfirmed && Boolean(leftTruncation) && Boolean(rightCensoring);
  const metadataReady = (!requested.timezone || Boolean(sourceTimezone.trim()))
    && (!requested.purchaseOnly || purchaseOnlyConfirmed)
    && (!requested.refundsUnsigned || refundsUnsignedConfirmed)
    && (!requested.coverage || coverageReady);
  const unresolvedFileRequirements = useMemo(() => {
    if (!validationError || needsConfirmation) return [];
    const metadataTerms = ['source_timezone', 'purchase_only', 'refunds_unsigned', 'immediate_availability_confirmed', 'coverage'];
    return validationError.missing_requirements.filter((requirement) =>
      !metadataTerms.some((term) => requirement.toLowerCase().includes(term)),
    );
  }, [validationError, needsConfirmation]);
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
      setFileError('This file exceeds the 60 MB limit (60,000,000 bytes).');
      return;
    }
    setFile(selected);
    setSourceTimezone('');
    setPurchaseOnlyConfirmed(false);
    setRefundsUnsignedConfirmed(false);
    setImmediateAvailabilityConfirmed(false);
    setCompletePurchaseHistory(false);
    setCoverageStart('');
    setCoverageEnd('');
    setCoverageZoneConfirmed(false);
    setNoCoverageGapsConfirmed(false);
    setLeftTruncation('');
    setRightCensoring('');
  };

  const buildMetadata = (): UploadMetadata => {
    const metadata: UploadMetadata = {};
    if (sourceTimezone.trim()) metadata.source_timezone = sourceTimezone.trim();
    if (purchaseOnlyConfirmed) metadata.purchase_only = true;
    if (refundsUnsignedConfirmed) metadata.refunds_unsigned = true;
    if (immediateAvailabilityConfirmed) metadata.immediate_availability_confirmed = true;
    if (coverageReady) {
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

  const submit = async (confirmed = false) => {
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
      const query = new URLSearchParams({ confirm_missing: String(confirmed) });
      if (completePurchaseHistory) query.set('complete_purchase_history', 'true');
      const result = await customFetch<UploadReceipt>(`${UPLOAD_URL}?${query}`, {
        method: 'POST',
        body: form,
        responseType: 'json',
      });
      if (workspaceRef.current !== requestWorkspace || result.workspace_id !== requestWorkspace) return;
      setReceipt(result);
      setOpenResultWhenReady(true);
    } catch (error) {
      if (workspaceRef.current !== requestWorkspace) return;
      const parsed = parseUploadError(error);
      setValidationError(parsed);
    } finally {
      if (workspaceRef.current === requestWorkspace) setSubmitting(false);
    }
  };

  const activeReceipt = receipt?.workspace_id === workspaceId ? receipt : null;
  const processing = activeReceipt?.status === 'processing';
  const stage = ((workflowQuery.data as WorkflowView | undefined)?.progress_stage ?? '').split(':')[0];
  const stageLabel: Record<string, string> = {
    queued: 'Waiting to start',
    loading_prepared: 'Loading validated transactions',
    statistics: 'Calculating KPIs and eligible predictions',
    segmentation: 'Grouping customers',
    behavior: 'Analyzing changes in customer behavior',
    trajectories: 'Calculating customer trajectories',
    functional: 'Analyzing purchase patterns',
    lifecycle: 'Comparing customer segments over time',
  };
  const canRetry = Boolean(validationError && !unresolvedFileRequirements.length &&
    (requested.timezone || requested.purchaseOnly || requested.refundsUnsigned || requested.coverage));

  return <div className="content clean-analysis">
    <h1>Upload data</h1>
    {processing ? <p role="status">Analyzing your data…{stageLabel[stage] && ` ${stageLabel[stage]}.`}</p> : <Panel
      title="Transaction file" note="CSV or single-sheet XLSX · maximum 60 MB (60,000,000 bytes)"
    >
      <label className="upload-drop" htmlFor="standardized-upload-file">
        <FileUp size={25} />
        <strong>{file?.name ?? 'Choose a CSV or XLSX file'}</strong>
        <input id="standardized-upload-file" type="file" accept=".csv,.xlsx" hidden disabled={submitting}
          data-testid="input-standardized-upload"
          onChange={(event) => selectFile(event.target.files?.[0] ?? null)} />
      </label>
      {file && !needsConfirmation && <label className="tiny">
        <input type="checkbox" checked={completePurchaseHistory} disabled={submitting}
          onChange={(event) => setCompletePurchaseHistory(event.target.checked)} />
        {' '}This file contains every purchase between its first and last purchase dates. Use it for predictions.
        {' '}Where availability timestamps are missing, purchases were recorded when they occurred.
      </label>}
      {fileError && <p role="alert">{fileError}</p>}
      {!sessionQuery.isLoading && !workspaceId && <p role="status">Select a dataset folder first.</p>}
      {needsConfirmation && <div className="clean-upload-review" role="region" aria-label="Missing fields">
        <h2>{validationError.message}</h2>
        <ul>{validationError.missing_requirements.map((item) => <li key={item}>{item}</li>)}</ul>
        {canConfirmTiming && <label className="tiny">
          <input type="checkbox" checked={immediateAvailabilityConfirmed}
            onChange={(event) => setImmediateAvailabilityConfirmed(event.target.checked)} /> I confirm each event was available to the business when it occurred.
        </label>}
        <button type="button" className="button" disabled={startDisabled}
          onClick={() => void submit(!(canConfirmTiming && immediateAvailabilityConfirmed))}>
          {canConfirmTiming && immediateAvailabilityConfirmed ? 'Check again' : 'Continue with available data'}
        </button>
        <button type="button" className="button ghost" onClick={() => {
          setImmediateAvailabilityConfirmed(false);
          setValidationError(null);
        }}>Cancel</button>
      </div>}

      {validationError && !needsConfirmation && <div className="clean-upload-review">
        <p role="alert">{validationError.message}</p>
        {requested.timezone && <label className="field-label">Source timezone
          <input className="input" value={sourceTimezone} onChange={(event) => setSourceTimezone(event.target.value)}
            placeholder="Example: Asia/Kolkata" autoComplete="off" />
        </label>}
        {requested.purchaseOnly && <label className="tiny">
          <input type="checkbox" checked={purchaseOnlyConfirmed}
            onChange={(event) => setPurchaseOnlyConfirmed(event.target.checked)} /> I confirm every row in this source is a purchase.
        </label>}
        {requested.refundsUnsigned && <label className="tiny">
          <input type="checkbox" checked={refundsUnsignedConfirmed}
            onChange={(event) => setRefundsUnsignedConfirmed(event.target.checked)} /> I confirm refunds are stored as unsigned positive amounts.
        </label>}
        {requested.coverage && <fieldset>
          <legend>Source coverage</legend>
          <label>Coverage start<input className="input" value={coverageStart} onChange={(event) => setCoverageStart(event.target.value)} placeholder="2025-01-01T00:00:00+05:30" /></label>
          <label>Coverage end (exclusive)<input className="input" value={coverageEnd} onChange={(event) => setCoverageEnd(event.target.value)} placeholder="2026-01-01T00:00:00+05:30" /></label>
          <label>Earlier records<select className="select" value={leftTruncation} onChange={(event) => setLeftTruncation(event.target.value as typeof leftTruncation)}><option value="">Choose one</option><option value="possible">May be missing</option><option value="known">Known to be missing</option><option value="excluded_by_design">Excluded by design</option></select></label>
          <label>Later records<select className="select" value={rightCensoring} onChange={(event) => setRightCensoring(event.target.value as typeof rightCensoring)}><option value="">Choose one</option><option value="possible">May be missing</option><option value="known">Known to be missing</option><option value="excluded_by_design">Excluded by design</option></select></label>
          <label><input type="checkbox" checked={coverageZoneConfirmed} onChange={(event) => setCoverageZoneConfirmed(event.target.checked)} /> I verified the boundaries and timezone.</label>
          <label><input type="checkbox" checked={noCoverageGapsConfirmed} onChange={(event) => setNoCoverageGapsConfirmed(event.target.checked)} /> I confirm there are no known gaps.</label>
        </fieldset>}
        {unresolvedFileRequirements.length > 0 && <ul>{unresolvedFileRequirements.map((item) => <li key={item}>{item}</li>)}</ul>}
      </div>}

      {!needsConfirmation && <button className="button" type="button" disabled={startDisabled}
        onClick={() => void submit()} data-testid="button-start-analysis">
        {submitting ? <><LoaderCircle size={16} /> Checking data…</> :
          canRetry ? 'Retry with confirmed information' : 'Start Analysis'}
      </button>}
    </Panel>}

    {activeReceipt?.status === 'failed' && <p role="alert">Analysis failed. Try uploading the file again.</p>}
    {!file && activeReceipt?.result_id && <button className="button secondary" type="button"
      onClick={() => navigate(`/customer-dashboard?result=${encodeURIComponent(activeReceipt.result_id!)}`)}>
      Open saved analysis
    </button>}
  </div>;
}
