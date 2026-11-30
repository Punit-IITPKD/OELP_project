import { FormEvent, useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { ArrowRight, CheckCircle2, RefreshCw, ShieldCheck, Sparkles } from 'lucide-react';
import {
  getGetIngestionCapabilitiesQueryKey,
  getGetIngestionWorkflowEventsQueryKey,
  getGetIngestionWorkflowQueryKey,
  getListIngestionWorkflowsQueryKey,
  getListPhase10ModelsQueryKey,
  getListPhase10ResultsQueryKey,
  useAssessIngestionWorkflow,
  useCancelPlatformJob,
  useConfirmPhase10Dependencies,
  useConfirmIngestionMappings,
  useCreateIngestionWorkflow,
  useDecideIngestionWorkflow,
  useGetIngestionCapabilities,
  useGetIngestionWorkflow,
  useGetIngestionWorkflowEvents,
  useListIngestionWorkflows,
  useListPhase10Models,
  useListPhase10Results,
  usePrepareIngestionWorkflow,
  useProfileIngestionWorkflow,
  useReassessIngestionWorkflow,
  useRunIngestionWorkflow,
} from '@workspace/api-client-react';
import type {
  Phase10ConfirmMappingsRequest,
  Phase10CoverageBoundarySource,
  Phase10CoverageLeftTruncation,
  Phase10CoverageRightCensoring,
  Phase10DecisionRequest,
  Phase10DependencyApprovalRequest,
  Phase10ExecutionSelectionOperation,
  Phase10ExecutionSelectionComparisonPurpose,
  Phase10MappingPolicyAmountMode,
  Phase10MappingPolicyGrain,
  Phase10MappingPolicyPurchaseAmountBasis,
  Phase10Phase103RequestSectionsItem,
  Phase10ProductionRequestForecastOutputsItem,
  Phase10RunRequest,
} from '@workspace/api-client-react';
import { readHostedCsrfToken } from './HostedApp';
import {
  approvalBinding,
  buildRunRequest,
  FORECAST_OUTPUTS,
  modulesForScope,
  sectionsForRun,
  sectionsFromModules,
  structuredApiError,
  WORKFLOW_MODULES,
  WORKFLOW_SECTIONS,
} from './phase10-workflow-requests';
import { CampaignReferenceFields, createReference, type ReferenceDraft } from './customer-campaign';
import type { ForecastOutput, WorkflowModule, WorkflowSection } from './phase10-workflow-requests';

type Upload = {
  id: string;
  file_name: string;
  format: string;
  row_count: number;
  column_count: number;
  status: string;
  expires_at: string;
};

type Candidate = { semantic_field: string; source_fields: string[]; confidence: string; evidence: string };
type ProfileColumn = { field: string; detected_type: string; null_count: number; distinct_count: number; classification: string };
type SourceProfile = {
  source: { source_id: string; format: string; role: string };
  profile: { row_count: number; columns: ProfileColumn[]; warnings: Array<{ code: string; detail: string }> };
  evidence: Array<{ field: string; classification: string; roles: Candidate[] }>;
  first_observed: string | null;
  last_observed: string | null;
  grain_hint: string;
};
type ProfileBundle = {
  profiles: SourceProfile[];
  proposals: Array<{
    source_id: string;
    automatic_roles: string[];
    manifest: {
      candidates: Candidate[];
      ambiguities: Array<{ semantic_field: string; question: string; candidates: Candidate[] }>;
      excluded: Array<{ field: string; reason: string }>;
    };
  }>;
  upload_inventory: Array<{ upload_id: string; format: string }>;
};
type SufficiencyDecision = {
  module: WorkflowModule;
  state: string;
  affected_outputs: string[];
  reason_code: string;
  reason: string;
  impact: string;
  missing_information: string[];
  fallback: { method: string; rationale: string; preserved_outputs: string[] } | null;
  confirmation_required: boolean;
  additional_evidence: {
    coverage_requested: { start: string; end_exclusive: string } | null;
    observations_requested: number | null;
    rationale: string;
  } | null;
};
type Assessment = {
  decision_id: string;
  dataset_version: string;
  scope_id: string;
  evidence: {
    eligible_customers: number;
    verified_events: number;
    repeat_customers: number;
    valid_record_fraction: number;
    verified_coverage: boolean;
    quarantined_or_rejected: number;
    currencies?: string[];
  };
  sufficiency: { decisions: SufficiencyDecision[] };
};
type Workflow = {
  id: string;
  revision: number;
  status: string;
  progress_stage: string;
  source_count: number;
  requested_modules: WorkflowModule[];
  profile: ProfileBundle | null;
  reconciliation: Record<string, unknown> | null;
  assessment: Assessment | null;
  decision: Record<string, unknown> | null;
  resolution: Record<string, unknown> | null;
  prepared_manifest: Record<string, unknown> | null;
  job_id: string | null;
  dataset_id: string | null;
  dataset_version_id: string | null;
  result_id: string | null;
  error_code: string | null;
  created_at: string;
  updated_at: string;
  expires_at: string;
};
type MappingState = {
  fields: Record<string, string>;
  timezone: string;
  dateOrder: '' | 'DMY' | 'MDY';
  eventLabels: { purchase: string; return: string; cancellation: string; other: string };
  purchaseOnly: boolean;
  customerIdApproved: boolean;
  availabilityConfirmed: boolean;
  grain: Phase10MappingPolicyGrain;
  amountMode: Phase10MappingPolicyAmountMode;
  amountBasis: Phase10MappingPolicyPurchaseAmountBasis;
  decimalMark: '.' | ',';
  currencyCode: string;
  refundsUnsigned: boolean;
  adjustmentsComplete: boolean;
  cancelValueKnown: boolean;
};
type StatisticsResult = {
  cutoff?: string;
  source_rows?: number;
  canonical_rows?: number;
  verified_purchases?: number;
  customers?: number;
  repeat_customers?: number;
  single_purchase_fraction?: number | null;
  observation_verified?: boolean;
  rejected_rows?: number;
  quarantined_rows?: number;
  duplicate_rows?: number;
  unavailable_fields?: string[];
  frequency_histogram?: Record<string, number>;
};
type ProgressEvent = {
  sequence: number;
  stage: string;
  state: string;
  details: Record<string, unknown> | null;
  occurred_at: string;
};

const API_ROOT = '/api/platform/phase10/ingestions';
const SOURCE_ROLES = ['transactions', 'order_headers', 'order_lines', 'customers', 'supplemental'] as const;
type SourceRole = typeof SOURCE_ROLES[number];
const MAPPING_FIELDS = [
  ['customer_id', 'Customer identifier'],
  ['event_id', 'Transaction or event identifier'],
  ['occurred_at', 'Event timestamp'],
  ['available_at', 'Point-in-time availability timestamp'],
  ['event_kind', 'Purchase, return, or cancellation type'],
  ['line_id', 'Transaction line identifier'],
  ['related_event_id', 'Related transaction identifier'],
  ['monetary', 'Transaction or line amount'],
  ['quantity', 'Quantity'],
  ['unit_price', 'Unit price'],
  ['currency', 'Currency code'],
  ['product_id', 'Product identifier (optional)'],
  ['category', 'Product category (optional)'],
  ['region', 'Region (optional)'],
  ['channel', 'Sales channel (optional)'],
] as const;
const MODULE_HORIZON_FIELDS: WorkflowModule[] = [
  'purchase_clock', 'stochastic_retention', 'next_purchase_date', 'next_purchase_amount',
];
type WorkflowScope = { sections: WorkflowSection[]; outputs: ForecastOutput[] };
type DependencyApproval = { reference: string; binding: string };

async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const headers = new Headers({ Accept: 'application/json' });
  if (body !== undefined) headers.set('Content-Type', 'application/json');
  if (method !== 'GET' && method !== 'HEAD') {
    const token = readHostedCsrfToken();
    if (token) headers.set('X-CSRF-Token', token);
  }
  const response = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null) as { detail?: string | { message?: string; code?: string } } | null;
    const detail = data?.detail;
    const message = typeof detail === 'string' ? detail : detail?.message;
    const structured = structuredApiError(data);
    const error = new Error(message || `Request failed (${response.status}).`) as Error & { code?: string };
    if (structured) error.code = structured.code;
    throw error;
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

function Panel({ title, children, note, wide = false }: { title: string; children: React.ReactNode; note?: string; wide?: boolean }) {
  return <section className={`hosted-panel${wide ? ' wide' : ''}`}><h2>{title}</h2>{note && <p>{note}</p>}{children}</section>;
}

function Heading({ title, description }: { title: string; description: string }) {
  return <header className="hosted-heading"><div><div className="hosted-kicker">Workspace / Phase 10 analysis</div><h1>{title}</h1><p>{description}</p></div></header>;
}

function Notice({ children, error = false }: { children: React.ReactNode; error?: boolean }) {
  return <div className={`hosted-alert${error ? ' error' : ''}`} role={error ? 'alert' : 'status'}>{children}</div>;
}

function defaultMapping(proposal: ProfileBundle['proposals'][number] | undefined): MappingState {
  const fields: Record<string, string> = {};
  for (const candidate of proposal?.manifest.candidates ?? []) {
    const field = MAPPING_FIELDS.find(([role]) => role === candidate.semantic_field);
    if (field) fields[field[0]] = candidate.source_fields[0] ?? '';
  }
  return {
    fields,
    timezone: 'UTC',
    dateOrder: '',
    eventLabels: { purchase: '', return: '', cancellation: '', other: '' },
    purchaseOnly: false,
    customerIdApproved: false,
    availabilityConfirmed: false,
    grain: 'event',
    amountMode: 'none',
    amountBasis: 'gross_purchase',
    decimalMark: '.',
    currencyCode: '',
    refundsUnsigned: false,
    adjustmentsComplete: false,
    cancelValueKnown: false,
  };
}

function isoDate(value: string) {
  return /^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00Z` : '';
}

function normalizedEventValues(labels: MappingState['eventLabels']) {
  const values: Record<string, 'purchase' | 'return' | 'cancellation' | 'other'> = {};
  for (const [kind, label] of Object.entries(labels) as Array<[keyof MappingState['eventLabels'], string]>) {
    const normalized = label.trim().toLocaleLowerCase().replace(/[^a-z0-9]/g, '');
    if (normalized) values[normalized] = kind;
  }
  return values;
}

function parseRequestedHorizons(values: Record<string, string>): Record<string, number> {
  return Object.fromEntries(Object.entries(values)
    .map(([module, value]) => [module, Number(value)])
    .filter(([, days]) => Number.isInteger(days) && Number(days) > 0));
}

export default function Phase10WorkflowPage() {
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [activeId, setActiveId] = useState('');
  const [selectedUploads, setSelectedUploads] = useState<string[]>([]);
  const [additionalUploads, setAdditionalUploads] = useState<string[]>([]);
  const [active, setActive] = useState<Workflow | null>(null);
  const [mappings, setMappings] = useState<Record<string, MappingState>>({});
  const [selectedModules, setSelectedModules] = useState<WorkflowModule[]>(['segmentation']);
  const [selectedSections, setSelectedSections] = useState<WorkflowSection[]>(['statistics', 'segmentation']);
  const [selectedForecastOutputs, setSelectedForecastOutputs] = useState<ForecastOutput[]>([]);
  const [selectedPreparationModules, setSelectedPreparationModules] = useState<WorkflowModule[]>([]);
  const [scopeByWorkflow, setScopeByWorkflow] = useState<Record<string, WorkflowScope>>({});
  const [sourceRoles, setSourceRoles] = useState<Record<string, SourceRole>>({});
  const [coverageStart, setCoverageStart] = useState('');
  const [coverageEndExclusive, setCoverageEndExclusive] = useState('');
  const [coverageBoundary, setCoverageBoundary] = useState<Exclude<Phase10CoverageBoundarySource, 'verified_source'>>('observed_rows');
  const [coverageTimezoneEvidence, setCoverageTimezoneEvidence] = useState('');
  const [leftTruncation, setLeftTruncation] = useState<Phase10CoverageLeftTruncation>('possible');
  const [rightCensoring, setRightCensoring] = useState<Phase10CoverageRightCensoring>('possible');
  const [monetarySemanticsConfirmed, setMonetarySemanticsConfirmed] = useState(false);
  const [requestedHorizons, setRequestedHorizons] = useState<Record<string, string>>({});
  const [comparableDays, setComparableDays] = useState('');
  const [executionOperation, setExecutionOperation] = useState<Phase10ExecutionSelectionOperation>('descriptive');
  const [executionModel, setExecutionModel] = useState('');
  const [executionEvidence, setExecutionEvidence] = useState('');
  const [executionComparison, setExecutionComparison] = useState('');
  const [executionComparisonPurpose, setExecutionComparisonPurpose] = useState<Exclude<Phase10ExecutionSelectionComparisonPurpose, null> | ''>('');
  const [monitoringOrigin, setMonitoringOrigin] = useState('');
  const [monitoringLabelAsOf, setMonitoringLabelAsOf] = useState('');
  const [trainingHorizon, setTrainingHorizon] = useState('');
  const [selectedRunHorizons, setSelectedRunHorizons] = useState<number[] | null>(null);
  const [lifecycleStart, setLifecycleStart] = useState('');
  const [lifecycleEnd, setLifecycleEnd] = useState('');
  const [trajectoryBinDays, setTrajectoryBinDays] = useState('14');
  const [trajectoryBins, setTrajectoryBins] = useState('12');
  const [trajectoryAlignment, setTrajectoryAlignment] = useState<'calendar_end' | 'customer_age'>('calendar_end');
  const [functionalCutoff, setFunctionalCutoff] = useState('');
  const [historyCurrency, setHistoryCurrency] = useState('');
  const [functionalMeasure, setFunctionalMeasure] = useState<'rate' | 'gross'>('rate');
  const [functionalSmoothing, setFunctionalSmoothing] = useState<'none' | 'moving_average'>('none');
  const [shapeNormalize, setShapeNormalize] = useState(true);
  const [explanationCustomers, setExplanationCustomers] = useState('');
  const [executionCurrency, setExecutionCurrency] = useState('');
  const [useGrossReference, setUseGrossReference] = useState(false);
  const [referenceDraft, setReferenceDraft] = useState<ReferenceDraft>({
    id: '', method: 'approved_user_scenario', evidence: '', interpretation: '', limitations: '', amounts: '',
  });
  const [authorizeTest, setAuthorizeTest] = useState(false);
  const [descriptiveMoney, setDescriptiveMoney] = useState(false);
  const [cutoff, setCutoff] = useState('');
  const [statistics, setStatistics] = useState<StatisticsResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [confirmedSourceCompatibility, setConfirmedSourceCompatibility] = useState(false);
  const [dependencyAcknowledgment, setDependencyAcknowledgment] = useState<DependencyApproval | null>(null);
  const queryClient = useQueryClient();
  const workflowListQuery = useListIngestionWorkflows({ query: { enabled: true, queryKey: getListIngestionWorkflowsQueryKey() } });
  const trackingJob = Boolean(activeId && active?.id === activeId && ['queued', 'running'].includes(active.status));
  const workflowQuery = useGetIngestionWorkflow(activeId, { query: {
    enabled: Boolean(activeId), queryKey: getGetIngestionWorkflowQueryKey(activeId),
    refetchInterval: trackingJob ? 2500 : false,
  } });
  const workflowEventsQuery = useGetIngestionWorkflowEvents(activeId, { query: {
    enabled: Boolean(activeId), queryKey: getGetIngestionWorkflowEventsQueryKey(activeId),
    refetchInterval: trackingJob ? 2500 : false,
  } });
  const progressEvents = (workflowEventsQuery.data?.events ?? []) as ProgressEvent[];
  const capabilitiesQuery = useGetIngestionCapabilities(activeId, { query: {
    enabled: Boolean(activeId) && !trackingJob, queryKey: getGetIngestionCapabilitiesQueryKey(activeId),
  } });
  const modelsQuery = useListPhase10Models({ query: { enabled: true, queryKey: getListPhase10ModelsQueryKey() } });
  const resultsQuery = useListPhase10Results({ query: { enabled: true } });
  const modelCatalog = modelsQuery.data as Record<string, unknown> | undefined;
  const modelRows = Array.isArray(modelCatalog?.models)
    ? modelCatalog.models.filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object' && !Array.isArray(item)))
      .filter((item) => typeof item.id === 'string' && typeof item.workflow_id === 'string' && typeof item.evidence_id === 'string')
    : [];
  const resultCatalog = resultsQuery.data as Record<string, unknown> | undefined;
  const resultRows = Array.isArray(resultCatalog?.results)
    ? resultCatalog.results.filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object' && !Array.isArray(item)))
      .filter((item) => typeof item.id === 'string' && typeof item.result_id === 'string' && typeof item.cutoff === 'string'
        && ['AVAILABLE', 'LIMITED'].includes(String(item.status)))
    : [];
  const savedResult = resultRows.find((item) => item.id === active?.result_id);
  const hasSavedStatistics = Array.isArray(savedResult?.sections) && savedResult.sections.some((section) =>
    section?.module === 'statistics' && !['UNAVAILABLE', 'FAILED', 'CANCELLED'].includes(section?.state));
  const recentModelDates = modelRows.slice(0, 3).map((item) => typeof item.created_at === 'string'
    ? new Date(item.created_at).toLocaleDateString()
    : null).filter((item): item is string => item !== null);
  const createWorkflowOperation = useCreateIngestionWorkflow();
  const reassessOperation = useReassessIngestionWorkflow();
  const profileOperation = useProfileIngestionWorkflow();
  const mappingOperation = useConfirmIngestionMappings();
  const assessOperation = useAssessIngestionWorkflow();
  const decisionOperation = useDecideIngestionWorkflow();
  const prepareOperation = usePrepareIngestionWorkflow();
  const runOperation = useRunIngestionWorkflow();
  const dependencyApprovalOperation = useConfirmPhase10Dependencies();
  const cancelJobOperation = useCancelPlatformJob();
  const workflowScope = active
    ? scopeByWorkflow[active.id] ?? { sections: sectionsFromModules(active.requested_modules), outputs: [] }
    : { sections: selectedSections, outputs: selectedForecastOutputs };
  const preparedDataset = active?.prepared_manifest?.dataset as { dataset_version?: string } | undefined;
  const currentCapabilities = capabilitiesQuery.data?.revision === active?.revision
    && capabilitiesQuery.data?.dataset_version === (preparedDataset?.dataset_version ?? null)
    ? capabilitiesQuery.data : undefined;
  const capabilityRows = currentCapabilities?.capabilities ?? [];
  const stagedUploads = uploads.filter((upload) => upload.status === 'staged');
  const availableForecastOutputs = capabilityRows
    .filter((item) => item.section === 'forecasts' && item.authorized && item.implementation === 'AVAILABLE'
      && item.readiness === 'AVAILABLE' && item.scientific_eligibility !== false && item.approved_horizons.length > 0)
    .map((item) => item.output)
    .filter((output): output is ForecastOutput => FORECAST_OUTPUTS.some((item) => item.id === output))
    .filter((output) => active?.requested_modules.includes(
      FORECAST_OUTPUTS.find((item) => item.id === output)?.module ?? 'segmentation',
    ));
  const runOutputs = workflowScope.outputs.filter((output) => availableForecastOutputs.includes(output));
  const sectionsForSubmission = sectionsForRun(workflowScope.sections);
  const canSubmitFromWorkflow = Boolean(active?.prepared_manifest && ['prepared', 'completed', 'failed', 'cancelled'].includes(active.status));
  const modulesForSubmission = modulesForScope(workflowScope.sections, runOutputs, executionOperation);
  const moduleScopeMismatch = Boolean(active && modulesForSubmission.some((module) => !active.requested_modules.includes(module)));
  const requestedModuleHorizons = parseRequestedHorizons(requestedHorizons);
  const selectedOutputCapabilities = runOutputs.map((output) => capabilityRows.find((item) =>
    item.section === 'forecasts' && item.output === output)).filter((item) => item !== undefined);
  const commonHorizons = selectedOutputCapabilities[0]?.approved_horizons.filter((horizon) =>
    selectedOutputCapabilities.every((item) => item.approved_horizons.includes(horizon))) ?? [];
  const isMonetary = (output: string) => FORECAST_OUTPUTS.some((item) => item.id === output && item.monetary);
  const moneyOutputCapabilities = selectedOutputCapabilities.filter((item) => isMonetary(item.output));
  const timingOutputCapabilities = selectedOutputCapabilities.filter((item) => !isMonetary(item.output));
  // The engine can explicitly abstain from money at shorter, certified timing horizons.
  const shorterTimingHorizons = moneyOutputCapabilities.length
    ? timingOutputCapabilities[0]?.approved_horizons.filter((horizon) =>
      commonHorizons.some((common) => horizon < common)
      && timingOutputCapabilities.every((item) => item.approved_horizons.includes(horizon))) ?? []
    : [];
  const supportedRunHorizons = [...new Set([...commonHorizons, ...shorterTimingHorizons])].sort((a, b) => a - b);
  const approvedRunHorizons = (selectedRunHorizons ?? commonHorizons).filter((horizon) =>
    supportedRunHorizons.includes(horizon));
  const includesMoneyHorizon = !moneyOutputCapabilities.length
    || approvedRunHorizons.some((horizon) => commonHorizons.includes(horizon));
  const preparedTrainingHorizon = commonHorizons.find((horizon) =>
    selectedOutputCapabilities.every((item) => Math.max(...item.approved_horizons) === horizon));
  const availableRunCurrencies = moneyOutputCapabilities.length && moneyOutputCapabilities.every((item) => item?.currency)
    ? moneyOutputCapabilities.slice(1).reduce((common, item) =>
      common.filter((currency) => currency === item?.currency),
    [String(moneyOutputCapabilities[0]?.currency)])
    : [];
  const dependencySectionModules: Record<string, WorkflowModule> = {
    statistics: 'segmentation',
    segmentation: 'segmentation',
    behavior: 'behavior_change',
    reliability: 'reliability',
    explainability: 'explainability',
    exposure: 'revenue_at_risk',
    retention: 'retention_optimization',
    trajectories: 'trajectory_fda',
    functional: 'trajectory_fda',
    lifecycle: 'segmentation',
    cohorts: 'stochastic_retention',
    drift: 'reliability',
  };
  const preparedModules = Array.isArray(active?.prepared_manifest?.modules)
    ? active.prepared_manifest.modules.filter((module): module is string => typeof module === 'string')
    : [];
  const dependencyModules = [...new Set(sectionsForSubmission
    .map((section) => section === 'drift'
      ? (executionOperation === 'descriptive' ? 'behavior_change' : 'reliability')
      : dependencySectionModules[section])
    .filter((module): module is WorkflowModule => Boolean(module))
    .filter((module) => !preparedModules.includes(module)))].sort();
  const dependencyModulesConfirmable = Boolean(active?.assessment && dependencyModules.length
    && dependencyModules.every((module) => active.assessment?.sufficiency.decisions.some((item) =>
      item.module === module && item.state === 'UNAVAILABLE' && item.reason_code === 'dependency_unavailable')));
  const trajectorySelected = sectionsForSubmission.includes('trajectories');
  const functionalSelected = sectionsForSubmission.includes('functional');
  const behaviorSelected = sectionsForSubmission.includes('behavior');
  const historyCurrencies = descriptiveMoney && active?.prepared_manifest?.monetary_preparation === true
    ? (active.assessment?.evidence.currencies ?? []).filter((value) => /^[A-Z]{3}$/.test(value)) : [];
  const approvedHistoryCurrency = historyCurrencies.includes(historyCurrency) ? historyCurrency : undefined;
  const explanationSelected = sectionsForSubmission.includes('explainability');
  const exposureSelected = sectionsForSubmission.includes('exposure');
  const exposureScope = exposureSelected && approvedRunHorizons.length === 1 && availableRunCurrencies.length === 1
    && runOutputs.includes('unconditional_revenue');
  const hasGrossReferenceInput = exposureSelected && useGrossReference;
  let grossReference: ReturnType<typeof createReference> | undefined;
  let grossReferenceError = '';
  if (hasGrossReferenceInput && exposureScope && currentCapabilities?.dataset_version && isoDate(cutoff)) {
    try {
      grossReference = createReference(referenceDraft, currentCapabilities.dataset_version, isoDate(cutoff), approvedRunHorizons[0], availableRunCurrencies[0]);
    } catch (cause) {
      grossReferenceError = cause instanceof Error ? cause.message : 'Review the gross revenue reference fields.';
    }
  }
  const explanationIds = explanationCustomers.split(/\r?\n/).map((id) => id.trim()).filter(Boolean);
  const validTrajectoryGrid = [Number(trajectoryBinDays), Number(trajectoryBins)].every(Number.isInteger)
    && Number(trajectoryBinDays) >= 1 && Number(trajectoryBinDays) <= 120 && Number(trajectoryBins) >= 3 && Number(trajectoryBins) <= 64;
  const currentRun = active && isoDate(cutoff)
    && (!trajectorySelected || validTrajectoryGrid)
    && (!functionalSelected || !functionalCutoff || functionalCutoff <= cutoff)
    && (!functionalSelected || functionalMeasure !== 'gross' || approvedHistoryCurrency)
    && (!explanationSelected || (explanationIds.length > 0 && explanationIds.length <= 1000))
    && (!exposureSelected || exposureScope) && (!hasGrossReferenceInput || grossReference)
    && (!sectionsForSubmission.includes('forecasts') || (runOutputs.length > 0 && approvedRunHorizons.length > 0 && includesMoneyHorizon))
    ? buildRunRequest({
      selectedSections: workflowScope.sections,
      outputs: runOutputs,
      cutoff: isoDate(cutoff),
      horizons: approvedRunHorizons,
      operation: executionOperation,
      workflowRevision: active.revision,
      datasetVersion: currentCapabilities?.dataset_version ?? undefined,
      evidenceId: executionEvidence || undefined,
      modelId: executionModel || undefined,
      comparisonResultId: executionComparison || undefined,
      comparisonPurpose: executionComparisonPurpose || undefined,
      trainingHorizon: Number(trainingHorizon) || undefined,
      monitoringOrigin: isoDate(monitoringOrigin) || undefined,
      monitoringLabelAsOf: isoDate(monitoringLabelAsOf) || undefined,
      currency: executionCurrency || undefined,
      lifecycleCutoffs: sectionsForSubmission.includes('lifecycle') ? [isoDate(lifecycleStart), isoDate(lifecycleEnd)] : undefined,
      trajectoryGrid: trajectorySelected ? { bin_days: Number(trajectoryBinDays), bins: Number(trajectoryBins), alignment: trajectoryAlignment,
        ...(approvedHistoryCurrency ? { currency: approvedHistoryCurrency } : {}) } : undefined,
      functional: functionalSelected ? { train_information_cutoff: isoDate(functionalCutoff) || isoDate(cutoff), measure: functionalMeasure,
        smoothing: functionalSmoothing, shape_normalize: shapeNormalize } : undefined,
      behaviorCurrency: behaviorSelected ? approvedHistoryCurrency : undefined,
      explanationCustomers: explanationIds,
      reference: grossReference,
      authorizeTest,
      descriptiveMoney,
    })
    : null;
  const currentApprovalBinding = currentRun ? approvalBinding(currentRun, dependencyModules) : '';
  const hasCurrentDependencyApproval = Boolean(dependencyAcknowledgment
    && dependencyAcknowledgment.binding === currentApprovalBinding);
  useEffect(() => {
    if (dependencyAcknowledgment && dependencyAcknowledgment.binding !== currentApprovalBinding) {
      setDependencyAcknowledgment(null);
    }
  }, [dependencyAcknowledgment, currentApprovalBinding]);
  const selectedModuleDecisions = active?.assessment?.sufficiency.decisions
    .filter((item) => active.requested_modules.includes(item.module)) ?? [];
  const readyModuleDecisions = selectedModuleDecisions
    .filter((item) => ['READY', 'READY_WITH_LIMITATIONS'].includes(item.state));
  const workflowEvidenceIds = currentCapabilities?.source_evidence_ids ?? [];
  const compatibleModels = modelRows.filter((model) => {
    if (typeof model.workflow_id !== 'string' || typeof model.evidence_id !== 'string') return false;
    return model.workflow_id === active?.id && workflowEvidenceIds.includes(model.evidence_id);
  });
  const descriptiveAllowed = !sectionsForSubmission.some((section) =>
    ['forecasts', 'reliability', 'explainability', 'exposure', 'retention'].includes(section))
    && (!sectionsForSubmission.includes('cohorts') || workflowEvidenceIds.length > 0);
  const availableWorkflowOperations: Phase10ExecutionSelectionOperation[] = [];
  if (descriptiveAllowed) availableWorkflowOperations.push('descriptive');
  const hasDrift = sectionsForSubmission.includes('drift');
  const modelOperationScope = sectionsForSubmission.includes('forecasts') && availableForecastOutputs.length > 0;
  if (modelOperationScope && workflowEvidenceIds.length && !hasDrift) {
    availableWorkflowOperations.push('develop', 'retrain');
  }
  if ((modelOperationScope || hasDrift) && compatibleModels.length) {
    if (!hasDrift) availableWorkflowOperations.push('evaluate');
    availableWorkflowOperations.push('predict');
  }
  if (modelOperationScope && modelRows.length && workflowEvidenceIds.length && !hasDrift) {
    availableWorkflowOperations.push('reassociate', 'monitor');
  }
  const descriptiveSectionsReady = sectionsForSubmission
    .filter((section) => section !== 'forecasts')
    .filter((section) => !['reliability', 'explainability', 'exposure', 'retention'].includes(section))
    .every((section) => capabilityRows.some((capability) => capability.section === section
      && capability.authorized && capability.implementation === 'AVAILABLE'
      && capability.readiness === 'AVAILABLE' && capability.scientific_eligibility !== false));
  const descriptiveMoneyReady = active?.prepared_manifest?.monetary_preparation === true
    && active.requested_modules.some((module) => ['segmentation', 'next_purchase_amount', 'trajectory_fda', 'behavior_change', 'revenue_at_risk'].includes(module));

  const reload = useCallback(async () => {
    const [uploadResponse, workflowResponse] = await Promise.all([
      api<{ uploads: Upload[] }>('/api/platform/uploads'),
      api<{ workflows: Workflow[] }>(API_ROOT),
    ]);
    setUploads(uploadResponse.uploads);
    setWorkflows(workflowResponse.workflows);
    if (activeId) {
      const current = workflowResponse.workflows.find((workflow) => workflow.id === activeId);
      if (current) setActive(current);
    }
  }, [activeId]);

  useEffect(() => {
    void reload().catch(() => setError('Workspace files and analysis workflows could not be loaded. Refresh to retry.'));
  }, [reload]);

  useEffect(() => {
    if (!active?.profile) return;
    setMappings((current) => {
      const next = { ...current };
      for (const profile of active.profile?.profiles ?? []) {
        if (!next[profile.source.source_id]) {
          const proposal = active.profile?.proposals.find((item) => item.source_id === profile.source.source_id);
          next[profile.source.source_id] = defaultMapping(proposal);
        }
      }
      return next;
    });
  }, [active?.id, active?.profile]);

  useEffect(() => {
    const workflow = workflowQuery.data as unknown as Workflow | undefined;
    if (!workflow || workflow.id !== activeId) return;
    const isNewer = (current: Workflow) =>
      workflow.id === current.id && workflow.updated_at > current.updated_at;
    // A response that started before a mutation must not restore its older state.
    setActive((current) => current && isNewer(current) ? workflow : current);
    setWorkflows((current) => {
      const previous = current.find((item) => item.id === workflow.id);
      return previous && isNewer(previous)
        ? current.map((item) => item.id === workflow.id ? workflow : item)
        : current;
    });
  }, [activeId, workflowQuery.data]);

  useEffect(() => {
    if (active?.result_id && active.status === 'completed') {
      void queryClient.invalidateQueries({ queryKey: getListPhase10ResultsQueryKey() });
      void queryClient.invalidateQueries({ queryKey: getListPhase10ModelsQueryKey() });
    }
  }, [active?.result_id, active?.status, queryClient]);

  useEffect(() => {
    setStatistics(null);
    if (!active?.result_id || active.status !== 'completed' || !hasSavedStatistics) return;
    let cancelled = false;
    void api<StatisticsResult>(`/api/platform/phase10/results/${active.result_id}/sections/statistics`)
      .then((result) => { if (!cancelled) setStatistics(result); })
      .catch(() => { if (!cancelled) setError('The analysis finished, but its descriptive summary could not be loaded.'); });
    return () => { cancelled = true; };
  }, [active?.result_id, active?.status, hasSavedStatistics]);

  const reconciliationReport = active?.reconciliation?.report as Record<string, unknown> | undefined;
  const authorizedResolution = active?.resolution?.outcome === 'authorized_preparation';
  const currentSourceUploadIds = new Set(active?.profile?.upload_inventory.map((item) => item.upload_id) ?? []);

  const updateActive = (workflow: Workflow, initialScope?: WorkflowScope) => {
    const scope = initialScope ?? scopeByWorkflow[workflow.id] ?? {
      sections: sectionsFromModules(workflow.requested_modules),
      outputs: [],
    };
    setScopeByWorkflow((current) => ({ ...current, [workflow.id]: scope }));
    setSelectedSections(scope.sections);
    setSelectedForecastOutputs(scope.outputs);
    setSelectedPreparationModules([]);
    setActive(workflow);
    setActiveId(workflow.id);
    void queryClient.invalidateQueries({ queryKey: getGetIngestionCapabilitiesQueryKey(workflow.id) });
    setExecutionModel('');
    setExecutionEvidence('');
    setExecutionComparison('');
    setExecutionComparisonPurpose('');
    setMonitoringOrigin('');
    setMonitoringLabelAsOf('');
    setExecutionOperation('descriptive');
    setTrainingHorizon('');
    setSelectedRunHorizons(null);
    setLifecycleStart('');
    setLifecycleEnd('');
    setFunctionalCutoff('');
    setHistoryCurrency('');
    setFunctionalMeasure('rate');
    setFunctionalSmoothing('none');
    setShapeNormalize(true);
    setExplanationCustomers('');
    setUseGrossReference(false);
    setReferenceDraft({ id: '', method: 'approved_user_scenario', evidence: '', interpretation: '', limitations: '', amounts: '' });
    setExecutionCurrency('');
    setAuthorizeTest(false);
    setDescriptiveMoney(false);
    setWorkflows((current) => [workflow, ...current.filter((item) => item.id !== workflow.id)]);
    setStatistics(null);
    setAdditionalUploads([]);
    setError('');
    setNotice('');
    setDependencyAcknowledgment(null);
  };

  async function perform<T>(action: () => Promise<T>, successMessage?: string) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await action();
      if (successMessage) setNotice(successMessage);
      return result;
    } catch (cause) {
      const detail = cause && typeof cause === 'object' && 'data' in cause ? structuredApiError(cause.data) : null;
      const message = detail?.message ?? (cause instanceof Error ? cause.message : 'That analysis step could not be completed.');
      const code = detail?.code ?? (cause && typeof cause === 'object' && 'code' in cause && typeof cause.code === 'string' ? cause.code : '');
      setError(code ? `${message} (${code})` : message);
      return null;
    } finally {
      setBusy(false);
    }
  }

  const createWorkflow = async (event: FormEvent) => {
    event.preventDefault();
    if (!selectedUploads.length) { setError('Select at least one staged file.'); return; }
    if (!selectedModules.length) { setError('Select at least one analytical module.'); return; }
    const result = await perform(async () => {
      const reference = await createWorkflowOperation.mutateAsync({ data: {
        upload_ids: selectedUploads,
        source_roles: Object.fromEntries(selectedUploads.map((uploadId) => [uploadId, sourceRoles[uploadId] ?? 'transactions'])),
        requested_modules: selectedModules,
      } });
      const workflow = await api<Workflow>(`${API_ROOT}/${reference.id}`);
      await queryClient.invalidateQueries({ queryKey: getListIngestionWorkflowsQueryKey() });
      return workflow;
    }, 'A private workflow was created with the selected analytical modules. Profile its sources to continue.');
    if (result) {
      setSelectedUploads([]);
      const scope = { sections: sectionsFromModules(result.requested_modules), outputs: [] };
      updateActive(result, scope);
      await reload().catch(() => undefined);
    }
  };

  const profileSources = async () => {
    if (!active) return;
    const result = await perform(async () => {
      await profileOperation.mutateAsync({ workflowId: active.id });
      await queryClient.invalidateQueries({ queryKey: getGetIngestionWorkflowQueryKey(active.id) });
      return api<Workflow>(`${API_ROOT}/${active.id}`);
    }, 'Source profile completed. Review the suggested fields before confirming.');
    if (result) updateActive(result);
  };

  const updateMapping = (sourceId: string, change: Partial<MappingState>) => {
    setMappings((current) => ({
      ...current,
      [sourceId]: { ...current[sourceId], ...change, fields: { ...current[sourceId]?.fields, ...change.fields } },
    }));
    setMonetarySemanticsConfirmed(false);
    setConfirmedSourceCompatibility(false);
  };

  const confirmMappings = async () => {
    if (!active?.profile) return;
    if (!confirmedSourceCompatibility) {
      setError('Confirm the selected files share compatible customer identifiers, transaction definitions, and event grain.');
      return;
    }
    try {
      const entries = active.profile.profiles.map((profile) => {
        const state = mappings[profile.source.source_id];
        if (!state?.fields.customer_id || !state.fields.occurred_at) {
          throw new Error('Map customer and event-time fields for every source.');
        }
        if (!state.fields.event_kind && !state.purchaseOnly) {
          throw new Error('Map an event type field or confirm that the source contains completed purchases only.');
        }
        if (!state.customerIdApproved) {
          throw new Error('Confirm the approved use of the customer identifier as a private workspace-scoped linkage key.');
        }
        if (active.requested_modules.some((module) => !['explainability', 'reliability'].includes(module))
          && !state.fields.event_id) {
          throw new Error('The requested modules require a transaction or event identifier. Product identifiers remain optional.');
        }
        if (active.requested_modules.some((module) => MODULE_HORIZON_FIELDS.includes(module as WorkflowModule))
          && !state.fields.available_at && !state.availabilityConfirmed) {
          throw new Error('Map a point-in-time availability field or confirm that event timestamps represent when records became available.');
        }
        if (state.amountMode !== 'none') {
          const amountFieldsReady = state.amountMode === 'quantity_times_price'
            ? Boolean(state.fields.quantity && state.fields.unit_price)
            : Boolean(state.fields.monetary);
          if (!amountFieldsReady) throw new Error('The selected amount basis requires the matching amount, quantity, and/or unit-price fields.');
          if (!state.fields.currency && !/^[A-Z]{3}$/.test(state.currencyCode.trim())) {
            throw new Error('Map a currency field or enter one confirmed three-letter currency code.');
          }
          if (!monetarySemanticsConfirmed) {
            throw new Error('Confirm the source’s purchase, return, cancellation, and amount-basis semantics before enabling monetary analysis.');
          }
        }
        const fieldMap = Object.fromEntries(Object.entries(state.fields).filter(([, sourceField]) => Boolean(sourceField)));
        const eventValues: Record<string, 'purchase' | 'return' | 'cancellation' | 'other'> = {};
        if (state.fields.event_kind) {
          Object.assign(eventValues, normalizedEventValues(state.eventLabels));
          if (!Object.keys(eventValues).length) {
            throw new Error('Enter at least one source event label and choose its purchase, return, cancellation, or other meaning.');
          }
        }
        return {
          source_id: profile.source.source_id,
          policy: {
            field_map: fieldMap,
            source_timezone: state.timezone.trim(),
            ...(state.dateOrder ? { date_order: state.dateOrder } : {}),
            decimal_mark: state.decimalMark,
            grain: state.grain,
            event_values: eventValues,
            default_kind: state.purchaseOnly ? 'purchase' as const : 'unknown' as const,
            currency: state.fields.currency ? undefined : (state.currencyCode.trim() || undefined),
            amount_mode: state.amountMode,
            purchase_amount_basis: state.amountBasis,
            currency_policy: 'per_currency' as const,
            immediate_availability_confirmed: Boolean(state.fields.available_at || state.availabilityConfirmed),
            direct_customer_id_approved: state.customerIdApproved,
            refunds_unsigned: state.refundsUnsigned,
            adjustments_complete: state.adjustmentsComplete,
            cancel_value_known: state.cancelValueKnown,
          },
        };
      });
      const hasMonetaryMapping = entries.some((entry) => entry.policy.amount_mode !== 'none');
      let coverage: Phase10ConfirmMappingsRequest['merge_plan']['coverage'] = null;
      if (coverageStart || coverageEndExclusive || coverageTimezoneEvidence.trim()) {
        if (!isoDate(coverageStart) || !isoDate(coverageEndExclusive) || !coverageTimezoneEvidence.trim()) {
          throw new Error('Provide both observation boundaries and timezone evidence, or leave the declared coverage fields blank.');
        }
        if (coverageStart >= coverageEndExclusive) {
          throw new Error('The exclusive observation end must be later than the observation start.');
        }
        coverage = {
          observed: { start: isoDate(coverageStart), end_exclusive: isoDate(coverageEndExclusive) },
          timezone_evidence: coverageTimezoneEvidence.trim(),
          boundary_source: coverageBoundary,
          gaps: [],
          left_truncation: leftTruncation,
          right_censoring: rightCensoring,
        };
      }
      const mappingRequest: Phase10ConfirmMappingsRequest = {
        mappings: entries,
        merge_plan: {
          source_ids: active.profile?.profiles.map((profile) => profile.source.source_id) ?? [],
          customer_namespace: 'workspace-customers',
          event_namespace: 'transaction-events',
          business_scope: 'primary-business',
          compatibility_confirmed: true,
          coverage,
          monetary_semantics_confirmed: hasMonetaryMapping && monetarySemanticsConfirmed,
        },
      };
      const result = await perform(async () => {
        await mappingOperation.mutateAsync({ workflowId: active.id, data: mappingRequest });
        await queryClient.invalidateQueries({ queryKey: getGetIngestionWorkflowQueryKey(active.id) });
        return api<Workflow>(`${API_ROOT}/${active.id}`);
      }, 'Confirmed mappings and created the canonical dataset.');
      if (result) updateActive(result);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Mappings could not be confirmed.');
    }
  };

  const assess = async () => {
    if (!active || !isoDate(cutoff)) { setError('Choose a valid cutoff date; it is interpreted at 00:00 UTC.'); return; }
    const needsComparableWindow = active.requested_modules.some((module) => module === 'trajectory_fda' || module === 'behavior_change');
    const comparableWindow = Number(comparableDays);
    if (needsComparableWindow && (!Number.isSafeInteger(comparableWindow) || comparableWindow < 1)) {
      setError('Enter a positive whole number of days for the comparable observation windows.');
      return;
    }
    const result = await perform(async () => {
      const horizons = Object.fromEntries(Object.entries(requestedModuleHorizons)
        .filter(([module]) => active.requested_modules.includes(module as WorkflowModule)));
      await assessOperation.mutateAsync({
        workflowId: active.id,
        data: { configuration: {
          requested_modules: active.requested_modules,
          cutoff: isoDate(cutoff),
          ...(Object.keys(horizons).length ? { horizons_days: horizons } : {}),
          ...(needsComparableWindow ? { comparable_window_days: comparableWindow } : {}),
        } },
      });
      await queryClient.invalidateQueries({ queryKey: getGetIngestionWorkflowQueryKey(active.id) });
      return api<Workflow>(`${API_ROOT}/${active.id}`);
    }, 'Evidence assessment completed. Review limitations before authorizing preparation.');
    if (result) updateActive(result);
  };

  const authorizePreparation = async (action: 'proceed_ready' | 'accept_fallback') => {
    if (!active?.assessment || !selectedPreparationModules.length) {
      setError('Select at least one module to prepare, and explicitly accept any fallback limitations.');
      return;
    }
    const targetState = action === 'accept_fallback' ? 'READY_WITH_LIMITATIONS' : 'READY';
    const selectedDecisions = readyModuleDecisions.filter((item) =>
      selectedPreparationModules.includes(item.module as WorkflowModule) && item.state === targetState);
    if (!selectedDecisions.length) { setError('The selected modules are not ready for preparation.'); return; }
    const limitedDecisions = action === 'accept_fallback' ? selectedDecisions : [];
    const decision: Phase10DecisionRequest = {
      decision: {
        decision_id: active.assessment.decision_id,
        dataset_version: active.assessment.dataset_version,
        scope_id: active.assessment.scope_id,
        action,
        modules: selectedDecisions.map((item) => item.module),
        acknowledged_limitations: limitedDecisions.map((item) => `${item.module}:${item.reason_code}`),
      },
    };
    const result = await perform(async () => {
      await decisionOperation.mutateAsync({ workflowId: active.id, data: decision });
      await queryClient.invalidateQueries({ queryKey: getGetIngestionWorkflowQueryKey(active.id) });
      return api<Workflow>(`${API_ROOT}/${active.id}`);
    }, 'Your preparation decision was recorded.');
    if (result) updateActive(result);
  };

  const resolveDecision = async (action: 'supply_data' | 'decline') => {
    if (!active?.assessment || !selectedModuleDecisions.length) return;
    const eligible = selectedModuleDecisions.filter((item) => action === 'supply_data'
      ? ['NEEDS_DATA', 'NEEDS_CONFIRMATION'].includes(item.state)
      : item.state === 'UNAVAILABLE');
    if (!eligible.length) {
      setError(action === 'supply_data'
        ? 'No selected module currently has a data or confirmation request.'
        : 'No selected module is marked scientifically unavailable.');
      return;
    }
    const decision: Phase10DecisionRequest = {
      decision: {
        decision_id: active.assessment.decision_id,
        dataset_version: active.assessment.dataset_version,
        scope_id: active.assessment.scope_id,
        action,
        modules: eligible.map((item) => item.module),
        acknowledged_limitations: [],
      },
    };
    const result = await perform(async () => {
      await decisionOperation.mutateAsync({ workflowId: active.id, data: decision });
      await queryClient.invalidateQueries({ queryKey: getGetIngestionWorkflowQueryKey(active.id) });
      return api<Workflow>(`${API_ROOT}/${active.id}`);
    }, action === 'supply_data' ? 'The engine requested a successor data revision.' : 'This analysis option was declined.');
    if (result) updateActive(result);
  };

  const startReassessment = async () => {
    if (!active || !additionalUploads.length) { setError('Select at least one additional staged file.'); return; }
    const result = await perform(async () => {
      const successor = await reassessOperation.mutateAsync({
        workflowId: active.id,
        data: {
          upload_ids: additionalUploads,
          source_roles: Object.fromEntries(additionalUploads.map((uploadId) => [uploadId, sourceRoles[uploadId] ?? 'transactions'])),
        },
      });
      await queryClient.invalidateQueries({ queryKey: getListIngestionWorkflowsQueryKey() });
      return api<Workflow>(`${API_ROOT}/${successor.id}`);
    }, 'A successor revision was created with the additional files.');
    if (result) updateActive(result);
  };

  const prepare = async () => {
    if (!active) return;
    const result = await perform(async () => {
      await prepareOperation.mutateAsync({ workflowId: active.id });
      await queryClient.invalidateQueries({ queryKey: getGetIngestionWorkflowQueryKey(active.id) });
      return api<Workflow>(`${API_ROOT}/${active.id}`);
    }, 'Prepared dataset saved to private storage.');
    if (result) updateActive(result);
  };

  const runAnalysis = async () => {
    if (!active || !isoDate(cutoff)) { setError('Choose a valid UTC cutoff date before running analysis.'); return; }
    if (!currentRun) { setError('The current scope has no capability-approved forecast outputs and horizons. Review the workflow capability response.'); return; }
    if (!availableWorkflowOperations.includes(executionOperation)) {
      setError('This execution operation is not permitted by the current workflow capabilities, evidence, or saved models.');
      return;
    }
    if (moduleScopeMismatch) {
      setError('The selected scope includes modules that were not requested and approved for this workflow. Create a new workflow to expand scope.');
      return;
    }
    if (executionOperation === 'descriptive' && !descriptiveSectionsReady) {
      setError('One or more selected descriptive sections are not authorized and scientifically ready for this workflow.');
      return;
    }
    if (sectionsForSubmission.includes('drift')) {
      if (!resultRows.some((item) => item.id === executionComparison) || !executionComparisonPurpose) {
        setError('Dataset comparison requires an authorized saved result and a supported comparison purpose.');
        return;
      }
      if (executionOperation === 'predict' && executionComparisonPurpose !== 'predictive_performance') {
        setError('Predictive drift comparison requires the predictive-performance purpose.');
        return;
      }
      if (executionOperation === 'descriptive' && executionComparisonPurpose === 'predictive_performance') {
        setError('Descriptive comparisons require distribution, composition, or customer-behavior purpose.');
        return;
      }
    } else if (executionComparison || executionComparisonPurpose) {
      setError('A comparison result and purpose are only valid when the drift section is selected.');
      return;
    }
    if ((executionOperation !== 'descriptive' || sectionsForSubmission.includes('cohorts')) && (!executionEvidence || !currentCapabilities?.dataset_version)) {
      setError('Select trusted evidence returned for this workflow and use its prepared dataset revision.');
      return;
    }
    if (['evaluate', 'predict', 'reassociate', 'monitor'].includes(executionOperation) && !executionModel) {
      setError('Select an existing governed model returned by the workspace model register.');
      return;
    }
    if (['evaluate', 'monitor'].includes(executionOperation) && !authorizeTest) {
      setError('Explicit independent TEST authorization is required for this operation.');
      return;
    }
    if (['develop', 'retrain'].includes(executionOperation)) {
      if (!authorizeTest) {
        setError('Model development or retraining requires explicit independent TEST authorization.');
        return;
      }
      if (!preparedTrainingHorizon || Number(trainingHorizon) !== preparedTrainingHorizon) {
        setError('Choose a training horizon returned as approved by the current capability response.');
        return;
      }
      if (runOutputs.some((output) => FORECAST_OUTPUTS.find((item) => item.id === output)?.monetary)
        && !availableRunCurrencies.includes(executionCurrency)) {
        setError('Choose a currency returned for every selected monetary output by the current capabilities.');
        return;
      }
    }
    if (sectionsForSubmission.includes('lifecycle')
      && (!isoDate(lifecycleStart) || !isoDate(lifecycleEnd)
        || !(lifecycleStart < lifecycleEnd && lifecycleEnd <= cutoff))) {
      setError('Choose two ordered lifecycle dates at or before the analysis cutoff.');
      return;
    }
    if (executionOperation === 'monitor') {
      if (!isoDate(monitoringOrigin) || !isoDate(monitoringLabelAsOf)
        || !(isoDate(monitoringOrigin) < isoDate(monitoringLabelAsOf) && isoDate(monitoringLabelAsOf) <= isoDate(cutoff))) {
        setError('Monitoring requires an origin date before the label-availability date, and the latter at or before the analysis cutoff.');
        return;
      }
    }
    if (['predict', 'evaluate'].includes(executionOperation)) {
      const selectedModel = compatibleModels.find((item) => item.id === executionModel);
      if (!selectedModel || selectedModel.evidence_id !== executionEvidence) {
        setError('Prediction and evaluation require a model registered for this workflow and its exact source evidence.');
        return;
      }
    }
    if (dependencyModules.length && executionOperation !== 'predict') {
      setError('The current scope has dependent modules that require an existing-model prediction and exact dependency confirmation.');
      return;
    }
    if (dependencyModules.length > 4) {
      setError('The backend dependency-confirmation contract supports at most four dependencies in one request.');
      return;
    }
    if (dependencyModules.length && !dependencyModulesConfirmable) {
      setError('The backend assessment does not identify every required dependency as an originally unavailable dependency. Acknowledgment is not permitted.');
      return;
    }
    if (dependencyModules.length && !hasCurrentDependencyApproval) {
      setError('The current request changed or has not been acknowledged. Confirm the exact request before submitting.');
      return;
    }
    const run: Phase10RunRequest = dependencyModules.length && dependencyAcknowledgment
      ? { ...currentRun, execution: { ...currentRun.execution, acknowledgment_reference: dependencyAcknowledgment.reference } }
      : currentRun;
    const result = await perform(async () => {
      const submission = await runOperation.mutateAsync({ workflowId: active.id, data: run });
      await queryClient.invalidateQueries({ queryKey: getGetIngestionWorkflowQueryKey(active.id) });
      return { ...active, ...submission.workflow as Partial<Workflow>, job_id: submission.job_id };
    }, 'Analysis job queued. This page will update as the worker progresses.');
    if (result) updateActive(result);
  };

  const confirmDependencies = async () => {
    if (!active || !currentRun) { setError('Choose a ready cutoff, output, horizon, and execution operation before dependency confirmation.'); return; }
    if (executionOperation !== 'predict' || !executionModel || !executionEvidence) {
      setError('Exact dependency confirmation is available only for an existing-model prediction with selected model and trusted evidence.');
      return;
    }
    if (!dependencyModules.length || dependencyModules.length > 4) {
      setError('The current capability response does not contain a confirmable dependency set.');
      return;
    }
    if (!dependencyModulesConfirmable) {
      setError('The original assessment does not authorize confirming this dependency set.');
      return;
    }
    const approval: Phase10DependencyApprovalRequest = { run: currentRun, modules: dependencyModules };
    const result = await perform(() => dependencyApprovalOperation.mutateAsync({ workflowId: active.id, data: approval }), 'Dependency approval recorded for the selected execution.');
    if (result?.acknowledgment_reference) {
      setDependencyAcknowledgment({ reference: result.acknowledgment_reference, binding: approvalBinding(currentRun, dependencyModules) });
    }
  };

  const cancelActiveJob = async () => {
    if (!active?.job_id) return;
    const result = await perform(() => cancelJobOperation.mutateAsync({ jobId: active.job_id as string, data: { reason: 'Cancellation requested by the workspace analyst.' } }), 'Cancellation requested. Worker events remain progress-only; saved result availability is authoritative.');
    if (result) {
      await queryClient.invalidateQueries({ queryKey: getGetIngestionWorkflowQueryKey(active.id) });
      await reload().catch(() => undefined);
    }
  };

  const saveWorkflowScope = (next: WorkflowScope) => {
    if (!active) return;
    setScopeByWorkflow((current) => ({ ...current, [active.id]: next }));
    setSelectedSections(next.sections);
    setSelectedForecastOutputs(next.outputs);
    setSelectedRunHorizons(null);
    setDependencyAcknowledgment(null);
  };

  const toggleSection = (section: WorkflowSection, checked: boolean) => {
    const sections = checked
      ? [...workflowScope.sections, section]
      : workflowScope.sections.filter((item) => item !== section);
    saveWorkflowScope({ ...workflowScope, sections });
  };

  const toggleForecastOutput = (output: ForecastOutput, checked: boolean) => {
    const outputs = checked
      ? [...workflowScope.outputs, output]
      : workflowScope.outputs.filter((item) => item !== output);
    const sections = outputs.length
      ? [...new Set([...workflowScope.sections, 'forecasts' as WorkflowSection])]
      : workflowScope.sections;
    saveWorkflowScope({ sections, outputs });
  };

  const changeExecutionOperation = (operation: Phase10ExecutionSelectionOperation) => {
    setExecutionOperation(operation);
    setExecutionModel('');
    setExecutionEvidence('');
    setExecutionComparison('');
    setExecutionComparisonPurpose('');
    setMonitoringOrigin('');
    setMonitoringLabelAsOf('');
    setTrainingHorizon('');
    setExecutionCurrency('');
    setAuthorizeTest(false);
    setDescriptiveMoney(false);
    setDependencyAcknowledgment(null);
  };

  const selectableSections = WORKFLOW_SECTIONS.filter(({ id, module }) => {
    if (id === 'drift') return active?.requested_modules.some((item) => ['behavior_change', 'reliability'].includes(item));
    return !module || active?.requested_modules.includes(module);
  });

  const selectModel = (modelId: string) => {
    setExecutionModel(modelId);
    if (['predict', 'evaluate'].includes(executionOperation)) {
      const model = modelRows.find((item) => item.id === modelId);
      setExecutionEvidence(typeof model?.evidence_id === 'string' ? model.evidence_id : '');
    }
  };

  return <div className="phase10-workflow">
    <Heading
      title="From private files to evidence."
      description="Select the analytical scope, confirm source semantics, review evidence, and run only the operations permitted by this workflow’s capabilities."
    />
    {(error || notice) && <Notice error={!!error}>{error || notice}</Notice>}
    <div className="hosted-banner">
      <span><strong>Governed scope.</strong> A selected module is only a request. The backend assessment, trusted evidence, saved models, and workflow capabilities determine what can run.</span>
      <span className="badge neutral"><ShieldCheck size={14} /> Private workspace</span>
    </div>

    <div className="hosted-grid">
      <Panel title="1. Choose staged source files" note="Only files staged in this workspace are selectable. Active workflows pin their sources until they finish or expire.">
        {stagedUploads.length ? <form className="hosted-form" onSubmit={createWorkflow}>
          <div className="hosted-list">{stagedUploads.map((upload) =>
            <div className="hosted-row" key={upload.id} style={{ alignItems: 'flex-start' }}>
              <label><input
                type="checkbox"
                checked={selectedUploads.includes(upload.id)}
                onChange={(event) => setSelectedUploads((current) => event.target.checked ? [...current, upload.id] : current.filter((id) => id !== upload.id))}
                aria-label={`Select ${upload.file_name}`}
              /> <span><strong>{upload.file_name}</strong><small>{upload.format.toUpperCase()} · {upload.row_count.toLocaleString()} rows · {upload.column_count} columns · expires {new Date(upload.expires_at).toLocaleString()}</small></span></label>
              {selectedUploads.includes(upload.id) && <label className="field">Source role<select className="select" aria-label={`Source role for ${upload.file_name}`} value={sourceRoles[upload.id] ?? 'transactions'} onChange={(event) => setSourceRoles((current) => ({ ...current, [upload.id]: event.target.value as SourceRole }))}>{SOURCE_ROLES.map((role) => <option key={role} value={role}>{role.replaceAll('_', ' ')}</option>)}</select></label>}
            </div>,
          )}</div>
          <fieldset className="phase10-module-options">
            <legend>Requested analytical modules</legend>
            <p>These selections are sent to creation, assessment, and decision. A request does not override scientific eligibility or trusted evidence.</p>
            {WORKFLOW_MODULES.map(({ id, label }) => <label key={id}><input type="checkbox" checked={selectedModules.includes(id)} onChange={(event) => setSelectedModules((current) => event.target.checked ? [...current, id] : current.filter((module) => module !== id))} />{label}</label>)}
          </fieldset>
          <button className="button" disabled={busy || !selectedUploads.length}>Create analysis workflow <ArrowRight /></button>
          <Link className="button secondary" to="/workspace">Stage source files</Link>
        </form> : <div className="hosted-empty">No staged files are available. <Link to="/workspace">Stage a CSV or XLSX file</Link> first.</div>}
      </Panel>

      <Panel title="2. Existing workflows" note="Resume a workflow while its staged sources remain pinned.">
        {workflowListQuery.isError && <Notice error>The generated workflow register could not be refreshed. Use refresh to retry.</Notice>}
        {modelsQuery.isError && <Notice>Model catalog is unavailable. Model-based operations remain unavailable until the governed register can be checked.</Notice>}
        {modelsQuery.isLoading && <div className="skeleton" aria-label="Loading model catalog" />}
        {!modelsQuery.isLoading && !modelsQuery.isError && <Notice>
          <strong>Workspace model register:</strong> {modelRows.length} saved model record{modelRows.length === 1 ? '' : 's'} returned. Viewing a saved result never initiates fitting or TEST evaluation.
          {recentModelDates.length > 0 && <small style={{ display: 'block', marginTop: 5 }}>Recent registration dates: {recentModelDates.join(' · ')}</small>}
        </Notice>}
        {workflows.length ? <div className="hosted-list">{workflows.map((workflow) =>
          <button key={workflow.id} type="button" className={`hosted-row phase10-workflow-choice${workflow.id === activeId ? ' selected' : ''}`} onClick={() => updateActive(workflow)}>
            <span><strong>{workflow.status.replaceAll('_', ' ')}</strong><small>{workflow.source_count} source file{workflow.source_count === 1 ? '' : 's'} · {workflow.progress_stage} · {new Date(workflow.updated_at).toLocaleString()}</small></span>
            <ArrowRight size={16} />
          </button>,
        )}</div> : <div className="hosted-empty">No analysis workflows have been created.</div>}
        <button className="button ghost" type="button" disabled={busy} onClick={() => {
          void Promise.all([reload(), queryClient.invalidateQueries({ queryKey: getGetIngestionCapabilitiesQueryKey(activeId) })])
            .catch(() => setError('Refresh failed.'));
        }}><RefreshCw size={15} /> Refresh</button>
      </Panel>
    </div>

    {active && <div className="hosted-grid phase10-workflow-steps">
      <Panel title="Workflow status" wide>
        <div className="hosted-row"><div><strong>{active.status.replaceAll('_', ' ')}</strong><small>{active.progress_stage} · updated {new Date(active.updated_at).toLocaleString()}</small></div><span className="badge neutral">{active.error_code ?? active.id.slice(0, 8)}</span></div>
        {workflowQuery.isError && <Notice error>Workflow detail could not be refreshed through the generated reader.</Notice>}
        {workflowEventsQuery.isError && <Notice>Progress events are temporarily unavailable. The saved result, when complete, remains authoritative.</Notice>}
        {workflowEventsQuery.isFetching && <div className="tiny" role="status">Refreshing workflow progress events…</div>}
        {capabilitiesQuery.isLoading ? <div className="skeleton" aria-label="Loading generated capabilities" /> :
          capabilitiesQuery.isError ? <Notice>Capability assessment is unavailable; no additional outputs are presumed.</Notice> :
            capabilityRows.length ? <div className="phase10-capabilities" aria-label="Generated execution capabilities"><strong>Generated capability assessment</strong>{capabilityRows.map((capability, index) => <div className="phase10-capability" key={`${capability.section}-${capability.output}-${index}`}><span><b>{capability.section} / {capability.output}</b><small>{capability.readiness.replaceAll('_', ' ')} · {capability.implementation.toLowerCase()} · {capability.authorized ? 'authorized' : 'not authorized'}</small>{capability.missing_information?.length ? <small>Missing information: {capability.missing_information.join(', ')}</small> : null}</span><span>{capability.confirmation_required ? 'Confirmation required' : capability.scientific_eligibility === null ? 'Eligibility not reported' : capability.scientific_eligibility ? 'Eligible' : 'Not eligible'}</span></div>)}</div> : <div className="tiny">No capability records were returned for this workflow.</div>}
        {active.error_code && <Notice error>The workflow stopped safely with code <strong>{active.error_code}</strong>. Review the sources and start a new workflow if you make corrections.</Notice>}
        {active.profile && <div className="hosted-actions"><button className="button secondary" type="button" disabled={busy || !['staged', 'profiled'].includes(active.status)} onClick={() => void profileSources()}><RefreshCw size={15} /> Re-profile sources</button></div>}
        {!active.profile && <button className="button" type="button" disabled={busy || !['staged', 'profiled'].includes(active.status)} onClick={() => void profileSources()}>Profile source files <ArrowRight /></button>}
        <div className="phase10-progress" aria-label="Workflow progress">
          {progressEvents.map((event) => <div className="phase10-progress-event" key={event.sequence}><span>{event.sequence}</span><div><strong>{event.stage.replaceAll('_', ' ')}</strong><small>{event.state.replaceAll('_', ' ')} · {new Date(event.occurred_at).toLocaleString()}</small></div></div>)}
        </div>
      </Panel>

      {active.profile && <Panel title="3. Review source profiles and mappings" wide note="The profile contains counts and field classifications, not source-row values. Map every source before reconciliation.">
        {active.profile.profiles.map((profile) => {
          const state = mappings[profile.source.source_id] ?? defaultMapping(active.profile?.proposals.find((item) => item.source_id === profile.source.source_id));
          const proposal = active.profile?.proposals.find((item) => item.source_id === profile.source.source_id);
          const updateField = (field: string, value: string) => updateMapping(profile.source.source_id, { fields: { [field]: value } });
          return <section className="phase10-source-card" key={profile.source.source_id}>
            <div className="hosted-row"><div><strong>Source {profile.source.source_id.slice(0, 10)}</strong><small>{profile.profile.row_count.toLocaleString()} rows · {profile.profile.columns.length} columns · {profile.grain_hint} grain hint</small></div><span className="badge neutral">{profile.source.format.toUpperCase()}</span></div>
            <div className="phase10-column-list"><strong>Fields and detected types</strong><div>{profile.profile.columns.map((column) => <span key={column.field}>{column.field} <small>({column.detected_type}; {column.classification})</small></span>)}</div></div>
            {proposal && <div className="phase10-proposal">
              <strong>Engine mapping proposal</strong>
              <div><b>Candidate fields:</b> {proposal.manifest.candidates.length ? proposal.manifest.candidates.map((candidate) => `${candidate.semantic_field}: ${candidate.source_fields.join(', ')} (${candidate.confidence})`).join(' · ') : 'No automatic candidates.'}</div>
              {proposal.manifest.ambiguities.map((ambiguity) => <div key={ambiguity.semantic_field}><b>Confirm:</b> {ambiguity.question} — {ambiguity.candidates.map((candidate) => candidate.source_fields.join(', ')).join(' or ')}</div>)}
              {proposal.manifest.excluded.map((item) => <div key={item.field}><b>Excluded:</b> {item.field} — {item.reason}</div>)}
            </div>}
            <div className="phase10-mapping-grid">
              {MAPPING_FIELDS.map(([field, label]) => <div className="field" key={field}>
                <label className="field-label" htmlFor={`${profile.source.source_id}-${field}`}>{label}</label>
                <select
                  className="select"
                  id={`${profile.source.source_id}-${field}`}
                  value={state.fields[field] ?? ''}
                  onChange={(event) => updateField(field, event.target.value)}
                  disabled={!['profiled', 'mapped'].includes(active.status)}
                >
                  <option value="">{field === 'product_id' || field === 'category' || field === 'region' || field === 'channel' || field === 'available_at' ? 'Not mapped (optional)' : 'Choose a field'}</option>
                  {profile.profile.columns.map((column) => <option key={column.field} value={column.field}>{column.field}</option>)}
                </select>
              </div>)}
            </div>
            <div className="phase10-form-row">
              <div className="field"><label className="field-label" htmlFor={`${profile.source.source_id}-timezone`}>Source time zone</label><input className="input" id={`${profile.source.source_id}-timezone`} value={state.timezone} onChange={(event) => updateMapping(profile.source.source_id, { timezone: event.target.value })} placeholder="UTC" disabled={!['profiled', 'mapped'].includes(active.status)} /></div>
              <div className="field"><label className="field-label" htmlFor={`${profile.source.source_id}-date-order`}>Ambiguous date order</label><select className="select" id={`${profile.source.source_id}-date-order`} value={state.dateOrder} onChange={(event) => updateMapping(profile.source.source_id, { dateOrder: event.target.value as MappingState['dateOrder'] })} disabled={!['profiled', 'mapped'].includes(active.status)}><option value="">ISO dates only</option><option value="DMY">Day / month / year</option><option value="MDY">Month / day / year</option></select></div>
            </div>
            <div className="phase10-form-row">
              <div className="field"><label className="field-label" htmlFor={`${profile.source.source_id}-grain`}>Source row grain</label><select className="select" id={`${profile.source.source_id}-grain`} value={state.grain} onChange={(event) => updateMapping(profile.source.source_id, { grain: event.target.value as Phase10MappingPolicyGrain })} disabled={!['profiled', 'mapped'].includes(active.status)}><option value="event">One row per transaction/event</option><option value="line">One row per transaction line</option><option value="unknown">Unknown / cannot confirm</option></select></div>
              <div className="field"><label className="field-label" htmlFor={`${profile.source.source_id}-decimal`}>Decimal mark</label><select className="select" id={`${profile.source.source_id}-decimal`} value={state.decimalMark} onChange={(event) => updateMapping(profile.source.source_id, { decimalMark: event.target.value as MappingState['decimalMark'] })} disabled={!['profiled', 'mapped'].includes(active.status)}><option value=".">Period (.)</option><option value=",">Comma (,)</option></select></div>
            </div>
            {state.fields.event_kind ? <div className="field">
              <span className="field-label">Map actual source event labels</span>
              <div className="phase10-mapping-grid">{(['purchase', 'return', 'cancellation', 'other'] as const).map((kind) => <div className="field" key={kind}>
                <label className="field-label" htmlFor={`${profile.source.source_id}-event-${kind}`}>{kind === 'purchase' ? 'Completed purchase label' : `${kind[0].toUpperCase()}${kind.slice(1)} label`}</label>
                <input className="input" id={`${profile.source.source_id}-event-${kind}`} value={state.eventLabels[kind]} onChange={(event) => updateMapping(profile.source.source_id, { eventLabels: { ...state.eventLabels, [kind]: event.target.value } })} placeholder={`Exact ${kind} label`} disabled={!['profiled', 'mapped'].includes(active.status)} />
              </div>)}</div>
              <small>Only enter labels that are present in this source. Normalization is applied before reconciliation.</small>
            </div> : <label className="phase10-confirm"><input type="checkbox" checked={state.purchaseOnly} onChange={(event) => updateMapping(profile.source.source_id, { purchaseOnly: event.target.checked })} disabled={!['profiled', 'mapped'].includes(active.status)} /> This source contains completed purchases only.</label>}
            <div className="phase10-form-row">
              <div className="field"><label className="field-label" htmlFor={`${profile.source.source_id}-amount-mode`}>Amount representation</label><select className="select" id={`${profile.source.source_id}-amount-mode`} value={state.amountMode} onChange={(event) => updateMapping(profile.source.source_id, { amountMode: event.target.value as Phase10MappingPolicyAmountMode })} disabled={!['profiled', 'mapped'].includes(active.status)}><option value="none">Do not use monetary values</option><option value="event_total">One amount per transaction</option><option value="line_total">One amount per line</option><option value="repeated_event_total">Transaction total repeated on every line</option><option value="quantity_times_price">Quantity × unit price</option></select></div>
              <div className="field"><label className="field-label" htmlFor={`${profile.source.source_id}-amount-basis`}>Purchase amount basis</label><select className="select" id={`${profile.source.source_id}-amount-basis`} value={state.amountBasis} onChange={(event) => updateMapping(profile.source.source_id, { amountBasis: event.target.value as Phase10MappingPolicyPurchaseAmountBasis })} disabled={!['profiled', 'mapped'].includes(active.status) || state.amountMode === 'none'}><option value="gross_purchase">Gross purchase</option><option value="net_after_adjustments">Net after adjustments</option></select></div>
            </div>
            {state.amountMode !== 'none' && <div className="phase10-form-row">
              <div className="field"><label className="field-label" htmlFor={`${profile.source.source_id}-currency-code`}>Single confirmed currency (only if no currency field is mapped)</label><input className="input" id={`${profile.source.source_id}-currency-code`} value={state.currencyCode} onChange={(event) => updateMapping(profile.source.source_id, { currencyCode: event.target.value.toUpperCase().slice(0, 3) })} placeholder="Three-letter code" disabled={!['profiled', 'mapped'].includes(active.status) || Boolean(state.fields.currency)} /></div>
            </div>}
            <div className="phase10-form-row">
              <label className="phase10-confirm"><input type="checkbox" checked={state.refundsUnsigned} onChange={(event) => updateMapping(profile.source.source_id, { refundsUnsigned: event.target.checked })} disabled={!['profiled', 'mapped'].includes(active.status) || state.amountMode === 'none'} /> Refund amounts are stored unsigned.</label>
              <label className="phase10-confirm"><input type="checkbox" checked={state.adjustmentsComplete} onChange={(event) => updateMapping(profile.source.source_id, { adjustmentsComplete: event.target.checked })} disabled={!['profiled', 'mapped'].includes(active.status) || state.amountMode === 'none'} /> All relevant adjustment rows are represented.</label>
              <label className="phase10-confirm"><input type="checkbox" checked={state.cancelValueKnown} onChange={(event) => updateMapping(profile.source.source_id, { cancelValueKnown: event.target.checked })} disabled={!['profiled', 'mapped'].includes(active.status) || state.amountMode === 'none'} /> Cancellation amount handling is known.</label>
            </div>
            <label className="phase10-confirm"><input type="checkbox" checked={state.customerIdApproved} onChange={(event) => updateMapping(profile.source.source_id, { customerIdApproved: event.target.checked })} disabled={!['profiled', 'mapped'].includes(active.status)} /> I approve using this customer field only as a private, workspace-scoped linkage key.</label>
            {!state.fields.available_at && <label className="phase10-confirm"><input type="checkbox" checked={state.availabilityConfirmed} onChange={(event) => updateMapping(profile.source.source_id, { availabilityConfirmed: event.target.checked })} disabled={!['profiled', 'mapped'].includes(active.status)} /> Event time is the point-in-time availability time for this source.</label>}
          </section>;
        })}
        {active.profile.profiles.length > 1 && <label className="phase10-confirm"><input type="checkbox" checked={confirmedSourceCompatibility} onChange={(event) => setConfirmedSourceCompatibility(event.target.checked)} disabled={!['profiled', 'mapped'].includes(active.status)} /> These files share compatible customer identifiers, event definitions, and one-row-per-transaction grain.</label>}
        {active.profile.profiles.length === 1 && <label className="phase10-confirm"><input type="checkbox" checked={confirmedSourceCompatibility} onChange={(event) => setConfirmedSourceCompatibility(event.target.checked)} disabled={!['profiled', 'mapped'].includes(active.status)} /> I reviewed the source and confirm its identifiers and transaction grain are compatible with the selected analysis.</label>}
        {active.profile.profiles.some((profile) => mappings[profile.source.source_id]?.amountMode !== 'none') && <label className="phase10-confirm"><input type="checkbox" checked={monetarySemanticsConfirmed} onChange={(event) => setMonetarySemanticsConfirmed(event.target.checked)} disabled={!['profiled', 'mapped'].includes(active.status)} /> I confirm the selected gross/net amount basis, currencies, refund signs, adjustment completeness, and cancellation treatment across all mapped sources.</label>}
        <div className="phase10-coverage">
          <h3>Observation coverage declarations</h3>
          <p>These are analyst declarations, not source verification. Do not infer a complete observation window from visible transaction dates.</p>
          <div className="phase10-form-row">
            <div className="field"><label className="field-label" htmlFor="phase10-coverage-start">Observed start (UTC date)</label><input className="input" type="date" id="phase10-coverage-start" value={coverageStart} onChange={(event) => setCoverageStart(event.target.value)} disabled={!['profiled', 'mapped'].includes(active.status)} /></div>
            <div className="field"><label className="field-label" htmlFor="phase10-coverage-end">Observed end, exclusive (UTC date)</label><input className="input" type="date" id="phase10-coverage-end" value={coverageEndExclusive} onChange={(event) => setCoverageEndExclusive(event.target.value)} disabled={!['profiled', 'mapped'].includes(active.status)} /></div>
            <div className="field"><label className="field-label" htmlFor="phase10-coverage-source">Boundary source</label><select className="select" id="phase10-coverage-source" value={coverageBoundary} onChange={(event) => setCoverageBoundary(event.target.value as Exclude<Phase10CoverageBoundarySource, 'verified_source'>)} disabled={!['profiled', 'mapped'].includes(active.status)}><option value="observed_rows">Observed transaction rows only</option><option value="user_confirmed">Confirmed by analyst from source documentation</option></select></div>
          </div>
          <div className="phase10-form-row">
            <div className="field"><label className="field-label" htmlFor="phase10-coverage-evidence">Timezone / boundary evidence</label><input className="input" id="phase10-coverage-evidence" value={coverageTimezoneEvidence} onChange={(event) => setCoverageTimezoneEvidence(event.target.value)} placeholder="Describe evidence; do not paste source rows" disabled={!['profiled', 'mapped'].includes(active.status)} /></div>
            <div className="field"><label className="field-label" htmlFor="phase10-left-truncation">Left truncation</label><select className="select" id="phase10-left-truncation" value={leftTruncation} onChange={(event) => setLeftTruncation(event.target.value as Phase10CoverageLeftTruncation)} disabled={!['profiled', 'mapped'].includes(active.status)}><option value="possible">Possible</option><option value="known">Known</option><option value="excluded_by_design">Excluded by design</option></select></div>
            <div className="field"><label className="field-label" htmlFor="phase10-right-censoring">Right censoring</label><select className="select" id="phase10-right-censoring" value={rightCensoring} onChange={(event) => setRightCensoring(event.target.value as Phase10CoverageRightCensoring)} disabled={!['profiled', 'mapped'].includes(active.status)}><option value="possible">Possible</option><option value="known">Known</option><option value="excluded_by_design">Excluded by design</option></select></div>
          </div>
        </div>
        <Notice>Optional product identifiers do not block customer-level retention analysis. Date boundaries and event times are never treated as proof that a source is complete or that no earlier purchases exist.</Notice>
        <button className="button" disabled={busy || !['profiled', 'mapped'].includes(active.status)} onClick={() => void confirmMappings()}>Confirm mappings and reconcile <ArrowRight /></button>
      </Panel>}

      {active.reconciliation && <Panel title="Reconciliation report" wide note="Only canonical counts and data-quality findings are shown; source rows are not returned.">
        <div className="hosted-stats">
          {Object.entries(reconciliationReport ?? {}).filter(([key, value]) => ['input_rows', 'accepted_rows', 'rejected_rows', 'quarantined_rows', 'duplicate_rows_removed'].includes(key) && typeof value === 'number').map(([key, value]) =>
            <div className="hosted-stat" key={key}><span>{key.replaceAll('_', ' ')}</span><strong>{Number(value).toLocaleString()}</strong></div>,
          )}
        </div>
        <div className="hosted-actions"><div className="field"><label className="field-label" htmlFor="phase10-cutoff">Analysis cutoff date (00:00 UTC)</label><input id="phase10-cutoff" className="input" type="date" value={cutoff} onChange={(event) => setCutoff(event.target.value)} disabled={['queued', 'running', 'completed'].includes(active.status)} /></div>
          {active.requested_modules.some((module) => MODULE_HORIZON_FIELDS.includes(module as WorkflowModule)) && <div className="phase10-mapping-grid">
            {active.requested_modules.filter((module): module is WorkflowModule => MODULE_HORIZON_FIELDS.includes(module as WorkflowModule)).map((module) => <div className="field" key={module}>
              <label className="field-label" htmlFor={`phase10-horizon-${module}`}>Proposed horizon for {WORKFLOW_MODULES.find((item) => item.id === module)?.label ?? module} (days)</label>
              <input className="input" id={`phase10-horizon-${module}`} type="number" min="1" step="1" value={requestedHorizons[module] ?? ''} onChange={(event) => setRequestedHorizons((current) => ({ ...current, [module]: event.target.value }))} disabled={!['reconciled', 'assessed'].includes(active.status)} />
            </div>)}
            <p className="hosted-muted">Only horizons authorized by the backend capability response can be selected for a run. A proposed horizon does not establish closure or scientific readiness.</p>
          </div>}
          {active.requested_modules.some((module) => module === 'trajectory_fda' || module === 'behavior_change') && <div className="field">
            <label className="field-label" htmlFor="phase10-comparable-days">Comparable observation window (days)</label>
            <input className="input" id="phase10-comparable-days" type="number" min={1} step={1} value={comparableDays}
              onChange={(event) => setComparableDays(event.target.value)} disabled={!['reconciled', 'assessed'].includes(active.status)} />
          </div>}
          <button className="button" disabled={busy || !['reconciled', 'assessed'].includes(active.status) || !cutoff} onClick={() => void assess()}>Assess data sufficiency <ArrowRight /></button>
        </div>
      </Panel>}

      {active.assessment && <Panel title="4. Evidence and decision" wide note="Each requested module has its own evidence decision. Sufficiency triage is not model validation, verified source closure, or authorization to train.">
        <div className="hosted-stats">
          <div className="hosted-stat"><span>Eligible customers</span><strong>{active.assessment.evidence.eligible_customers.toLocaleString()}</strong></div>
          <div className="hosted-stat"><span>Verified events</span><strong>{active.assessment.evidence.verified_events.toLocaleString()}</strong></div>
          <div className="hosted-stat"><span>Repeat customers</span><strong>{active.assessment.evidence.repeat_customers.toLocaleString()}</strong></div>
          <div className="hosted-stat"><span>Valid records</span><strong>{(active.assessment.evidence.valid_record_fraction * 100).toFixed(1)}%</strong></div>
        </div>
        {selectedModuleDecisions.length ? <div className="phase10-decision-list">{selectedModuleDecisions.map((decision) => {
          const ready = ['READY', 'READY_WITH_LIMITATIONS'].includes(decision.state);
          const module = decision.module as WorkflowModule;
          return <article className="phase10-decision" key={decision.module}>
            <div className="phase10-decision-heading"><strong>{WORKFLOW_MODULES.find((item) => item.id === module)?.label ?? decision.module}</strong><span className={`badge ${ready ? 'good' : 'neutral'}`}>{decision.state.replaceAll('_', ' ')}</span></div>
            <p>{decision.reason}</p>
            <small>Reason: {decision.reason_code.replaceAll('_', ' ')} · {decision.impact}</small>
            {decision.affected_outputs.length > 0 && <p><b>Affected outputs:</b> {decision.affected_outputs.join(', ')}</p>}
            {decision.missing_information.length > 0 && <ul>{decision.missing_information.map((item) => <li key={item}>{item.replaceAll('_', ' ')}</li>)}</ul>}
            {decision.additional_evidence && <div className="phase10-evidence-request"><b>Additional evidence requested</b><p>{decision.additional_evidence.rationale}</p>{decision.additional_evidence.observations_requested !== null && <small>Requested observations: {decision.additional_evidence.observations_requested}</small>}{decision.additional_evidence.coverage_requested && <small>Requested coverage: {decision.additional_evidence.coverage_requested.start} to {decision.additional_evidence.coverage_requested.end_exclusive} (end exclusive)</small>}</div>}
            {decision.fallback && <div className="phase10-fallback"><b>Supported alternative: {decision.fallback.method.replaceAll('_', ' ')}</b><p>{decision.fallback.rationale}</p><small>Preserves: {decision.fallback.preserved_outputs.join(', ')}</small></div>}
            {ready && !active.resolution && <label className="phase10-confirm"><input type="checkbox" checked={selectedPreparationModules.includes(module)} onChange={(event) => setSelectedPreparationModules((current) => event.target.checked ? [...current, module] : current.filter((item) => item !== module))} disabled={busy} />{decision.state === 'READY_WITH_LIMITATIONS' ? 'Select and explicitly accept this fallback limitation' : 'Select this module for preparation'}</label>}
          </article>;
        })}</div> : <Notice>No sufficiency decisions were returned for the requested modules. Preparation is not available.</Notice>}
        {!active.resolution && selectedPreparationModules.some((module) => selectedModuleDecisions.some((item) => item.module === module && item.state === 'READY')) && <button className="button" disabled={busy} onClick={() => void authorizePreparation('proceed_ready')}>Prepare selected ready modules <CheckCircle2 /></button>}
        {!active.resolution && selectedPreparationModules.some((module) => selectedModuleDecisions.some((item) => item.module === module && item.state === 'READY_WITH_LIMITATIONS')) && <button className="button secondary" disabled={busy} onClick={() => void authorizePreparation('accept_fallback')}>Accept selected limitations and prepare <CheckCircle2 /></button>}
        {!active.resolution && selectedModuleDecisions.some((item) => ['NEEDS_DATA', 'NEEDS_CONFIRMATION'].includes(item.state)) && <button className="button secondary" disabled={busy} onClick={() => void resolveDecision('supply_data')}>Request the specified additional data and reassess <ArrowRight /></button>}
        {!active.resolution && selectedModuleDecisions.some((item) => item.state === 'UNAVAILABLE') && <button className="button ghost" disabled={busy} onClick={() => void resolveDecision('decline')}>Decline unavailable module scope</button>}
        {authorizedResolution && <div className="hosted-actions"><button className="button" disabled={busy || active.status !== 'assessed'} onClick={() => void prepare()}>Prepare private dataset <ArrowRight /></button><span className="hosted-muted">Preparation requires your recorded decision above.</span></div>}
        {(active.resolution?.outcome === 'reassessment_required' || active.status === 'completed') && <div className="phase10-reassessment">
          <h3>{active.status === 'completed' ? 'Append data to this analysis' : 'Additional information requested'}</h3>
          <p>Select new staged files and their source roles. The successor uses the original staged files and requires its own mapping, assessment and evidence.</p>
          <div className="hosted-list">{uploads.filter((upload) => upload.status === 'staged' && !currentSourceUploadIds.has(upload.id)).map((upload) =>
            <div className="hosted-row" key={upload.id}><label><input type="checkbox" checked={additionalUploads.includes(upload.id)} onChange={(event) => setAdditionalUploads((current) => event.target.checked ? [...current, upload.id] : current.filter((id) => id !== upload.id))} /> <span><strong>{upload.file_name}</strong><small>{upload.format.toUpperCase()} · {upload.row_count.toLocaleString()} rows</small></span></label>{additionalUploads.includes(upload.id) && <label className="field">Source role<select className="select" aria-label={`Source role for ${upload.file_name}`} value={sourceRoles[upload.id] ?? 'transactions'} onChange={(event) => setSourceRoles((current) => ({ ...current, [upload.id]: event.target.value as SourceRole }))}>{SOURCE_ROLES.map((role) => <option key={role} value={role}>{role.replaceAll('_', ' ')}</option>)}</select></label>}</div>,
          )}</div>
          {!uploads.some((upload) => upload.status === 'staged' && !currentSourceUploadIds.has(upload.id)) && <Link className="button secondary" to="/workspace">Stage additional source files</Link>}
          <button className="button" disabled={busy || !additionalUploads.length} onClick={() => void startReassessment()}>Create successor revision <ArrowRight /></button>
        </div>}
        {active.resolution?.outcome === 'declined' && <Notice>The selected analysis was declined. No dataset or result will be generated from this decision.</Notice>}
      </Panel>}

      {active.prepared_manifest && <Panel title="5. Governed analysis execution" wide note="Choose only prepared sections, capability-approved outputs and horizons. Existing models remain immutable; TEST access is explicit and never inferred from a model listing.">
        <div className="hosted-row"><div><strong>Prepared dataset</strong><small>{String(active.prepared_manifest.prepared_id ?? active.dataset_version_id ?? 'Ready')} · revision {active.revision} · {preparedModules.length ? preparedModules.join(', ') : 'module list unavailable'}</small></div><span className="badge neutral">{active.status}</span></div>
        {canSubmitFromWorkflow && <>
          <fieldset className="phase10-module-options">
            <legend>Run sections</legend>
            {selectableSections.map(({ id, label }) => <label key={id}><input type="checkbox" checked={workflowScope.sections.includes(id)} onChange={(event) => toggleSection(id, event.target.checked)} disabled={busy} />{label}</label>)}
          </fieldset>
          <div className="phase10-output-options">
            <h3>Forecast outputs available to this workflow</h3>
            {availableForecastOutputs.length ? <div className="phase10-module-options">{availableForecastOutputs.map((output) => {
              const definition = FORECAST_OUTPUTS.find((item) => item.id === output);
              const capability = capabilityRows.find((item) => item.section === 'forecasts' && item.output === output);
              return <label key={output}><input type="checkbox" checked={workflowScope.outputs.includes(output)} onChange={(event) => toggleForecastOutput(output, event.target.checked)} disabled={busy || !sectionsForSubmission.includes('forecasts')} />{definition?.label ?? output}{capability && <small> · approved horizons: {capability.approved_horizons.join(', ') || 'none'}{capability.currency ? ` · currency ${capability.currency}` : ''}</small>}</label>;
            })}</div> : <Notice>No forecast output is currently marked authorized, scientifically eligible, and horizon-ready by this workflow’s capability response.</Notice>}
          </div>
          {workflowScope.sections.includes('forecasts') && !workflowScope.outputs.length && <Notice error>Select at least one available output; forecast requests without a capability-approved output are blocked.</Notice>}
          {sectionsForSubmission.includes('forecasts') && runOutputs.length > 0 && !supportedRunHorizons.length && <Notice error>The selected outputs have no common approved horizon. Narrow the output selection or request a new assessment.</Notice>}
          {supportedRunHorizons.length > 1 && <fieldset className="phase10-module-options">
            <legend>Run forecast horizons</legend>
            {supportedRunHorizons.map((horizon) => <label key={horizon}><input type="checkbox"
              checked={approvedRunHorizons.includes(horizon)} disabled={busy}
              onChange={(event) => setSelectedRunHorizons(event.target.checked
                ? [...approvedRunHorizons, horizon].sort((a, b) => a - b)
                : approvedRunHorizons.filter((days) => days !== horizon))}
            />{horizon} days {shorterTimingHorizons.includes(horizon) && !commonHorizons.includes(horizon) && '(timing only)'}</label>)}
            {(!approvedRunHorizons.length || !includesMoneyHorizon) && <Notice>Choose an approved horizon for every selected output.</Notice>}
          </fieldset>}
          {moduleScopeMismatch && <Notice error>The selected sections require modules that were not requested and approved when this workflow was created. Create a new workflow with the required module scope.</Notice>}
          <div className="phase10-form-row">
            <div className="field"><label className="field-label" htmlFor="phase10-operation">Execution operation</label><select className="select" id="phase10-operation" value={executionOperation} onChange={(event) => changeExecutionOperation(event.target.value as Phase10ExecutionSelectionOperation)}>{!availableWorkflowOperations.includes(executionOperation) && <option value={executionOperation} disabled>{executionOperation.replaceAll('_', ' ')} is not currently permitted</option>}{availableWorkflowOperations.map((operation) => <option key={operation} value={operation}>{operation.replaceAll('_', ' ')}</option>)}</select></div>
            <div className="field"><label className="field-label" htmlFor="phase10-run-cutoff">Run cutoff (00:00 UTC)</label><input className="input" type="date" id="phase10-run-cutoff" value={cutoff} onChange={(event) => setCutoff(event.target.value)} disabled={busy} /></div>
          </div>
          {sectionsForSubmission.includes('lifecycle') && <div className="phase10-form-row">
            <div className="field"><label className="field-label" htmlFor="phase10-lifecycle-start">First lifecycle cutoff (UTC)</label><input className="input" type="date" id="phase10-lifecycle-start" value={lifecycleStart} onChange={(event) => setLifecycleStart(event.target.value)} disabled={busy} /></div>
            <div className="field"><label className="field-label" htmlFor="phase10-lifecycle-end">Second lifecycle cutoff (UTC)</label><input className="input" type="date" id="phase10-lifecycle-end" value={lifecycleEnd} onChange={(event) => setLifecycleEnd(event.target.value)} disabled={busy} max={cutoff || undefined} /></div>
          </div>}
          {(trajectorySelected || behaviorSelected) && historyCurrencies.length > 0 && <label className="field">Observed gross currency
            <select className="select" value={historyCurrency} onChange={(event) => {
              setHistoryCurrency(event.target.value);
              if (!event.target.value) setFunctionalMeasure('rate');
            }}><option value="">Timing evidence only</option>{historyCurrencies.map((currency) => <option key={currency} value={currency}>{currency}</option>)}</select>
          </label>}
          {trajectorySelected && <fieldset className="phase10-form-row">
            <legend>Trajectory grid</legend>
            <label>Days per bin <input className="input" type="number" min={1} max={120} value={trajectoryBinDays} onChange={(event) => setTrajectoryBinDays(event.target.value)} /></label>
            <label>Number of bins <input className="input" type="number" min={3} max={64} value={trajectoryBins} onChange={(event) => setTrajectoryBins(event.target.value)} /></label>
            <label>Alignment <select className="select" value={trajectoryAlignment} onChange={(event) => setTrajectoryAlignment(event.target.value as typeof trajectoryAlignment)}>
              <option value="calendar_end">Calendar cutoff</option><option value="customer_age">Customer age</option>
            </select></label>
            {functionalSelected && <label>Functional fit cutoff (UTC) <input className="input" type="date" max={cutoff || undefined} value={functionalCutoff} onChange={(event) => setFunctionalCutoff(event.target.value)} /><small>Leave blank to use the run cutoff.</small></label>}
            {functionalSelected && <>
              <label>Functional measure <select className="select" value={functionalMeasure} onChange={(event) => setFunctionalMeasure(event.target.value as typeof functionalMeasure)}>
                <option value="rate">Purchases per exposed day</option>{approvedHistoryCurrency && <option value="gross">Gross per bin ({approvedHistoryCurrency})</option>}
              </select></label>
              <label>Functional smoothing <select className="select" value={functionalSmoothing} onChange={(event) => setFunctionalSmoothing(event.target.value as typeof functionalSmoothing)}>
                <option value="none">None</option><option value="moving_average">Moving average (3 bins)</option>
              </select></label>
              <label className="phase10-confirm"><input type="checkbox" checked={shapeNormalize} onChange={(event) => setShapeNormalize(event.target.checked)} /> Normalize curve shape</label>
            </>}
            {!validTrajectoryGrid && <Notice error>Enter 1–120 days per bin and 3–64 bins.</Notice>}
          </fieldset>}
          {explanationSelected && <label className="field">Customer IDs to explain, one per line <textarea className="input" value={explanationCustomers} onChange={(event) => setExplanationCustomers(event.target.value)} />
            <small>Enter 1–1,000 IDs from the approved dataset. Explanations use the first selected horizon.</small>
          </label>}
          {exposureSelected && <div>
            {!exposureScope && <Notice error>Choose unconditional expected gross revenue in one approved currency and one horizon.</Notice>}
            <label className="phase10-confirm"><input type="checkbox" checked={useGrossReference} onChange={(event) => setUseGrossReference(event.target.checked)} /> Compare against an approved gross revenue reference</label>
            {useGrossReference && <CampaignReferenceFields value={referenceDraft} onChange={setReferenceDraft} />}
            {grossReferenceError && <Notice error>{grossReferenceError}</Notice>}
          </div>}
          {sectionsForSubmission.includes('drift') && <div className="phase10-form-row">
            <div className="field"><label className="field-label" htmlFor="phase10-comparison-result">Authorized saved comparison result</label><select className="select" id="phase10-comparison-result" value={executionComparison} onChange={(event) => setExecutionComparison(event.target.value)}><option value="">Choose a saved result</option>{resultRows.map((item) => <option key={String(item.id)} value={String(item.id)}>{String(item.status)} · cutoff {String(item.cutoff).slice(0, 10)} · result {String(item.id).slice(0, 8)}</option>)}</select></div>
            <div className="field"><label className="field-label" htmlFor="phase10-comparison-purpose">Comparison purpose</label><select className="select" id="phase10-comparison-purpose" value={executionComparisonPurpose} onChange={(event) => setExecutionComparisonPurpose(event.target.value as typeof executionComparisonPurpose)}><option value="">Choose a purpose</option>{(executionOperation === 'predict' ? ['predictive_performance'] : ['distribution', 'composition', 'customer_behavior']).map((purpose) => <option key={purpose} value={purpose}>{purpose.replaceAll('_', ' ')}</option>)}</select></div>
          </div>}
          {(executionOperation !== 'descriptive' || sectionsForSubmission.includes('cohorts')) && <div className="phase10-form-row">
            <div className="field"><label className="field-label" htmlFor="phase10-run-evidence">Trusted evidence returned for this workflow</label><select className="select" id="phase10-run-evidence" value={executionEvidence} onChange={(event) => setExecutionEvidence(event.target.value)}><option value="">Choose an evidence record</option>{workflowEvidenceIds.map((id) => <option key={id} value={id}>Source evidence · {id.slice(0, 8)}</option>)}</select>{!workflowEvidenceIds.length && <small>No trusted source-closure evidence is registered for this workflow. Do not fabricate evidence or dates.</small>}</div>
            {['evaluate', 'predict', 'reassociate', 'monitor'].includes(executionOperation) && <div className="field"><label className="field-label" htmlFor="phase10-run-model">Saved governed model</label><select className="select" id="phase10-run-model" value={executionModel} onChange={(event) => selectModel(event.target.value)}><option value="">Choose a saved model</option>{(executionOperation === 'predict' || executionOperation === 'evaluate' ? compatibleModels : modelRows).map((model) => <option key={String(model.id)} value={String(model.id)}>{model.workflow_id === active.id ? 'This workflow' : 'Other workflow'} · registered {typeof model.created_at === 'string' ? new Date(model.created_at).toLocaleDateString() : 'date unavailable'} · model {String(model.id).slice(0, 8)}</option>)}</select></div>}
          </div>}
          {['develop', 'retrain'].includes(executionOperation) && <div className="phase10-form-row">
            <div className="field"><label className="field-label" htmlFor="phase10-training-horizon">Approved training horizon</label><select className="select" id="phase10-training-horizon" value={trainingHorizon} onChange={(event) => setTrainingHorizon(event.target.value)}><option value="">Choose an approved horizon</option>{preparedTrainingHorizon && <option value={preparedTrainingHorizon}>{preparedTrainingHorizon} days</option>}</select></div>
            {runOutputs.some((output) => FORECAST_OUTPUTS.find((item) => item.id === output)?.monetary) && <div className="field"><label className="field-label" htmlFor="phase10-training-currency">Capability-approved model currency</label><select className="select" id="phase10-training-currency" value={executionCurrency} onChange={(event) => setExecutionCurrency(event.target.value)}><option value="">Choose a currency</option>{availableRunCurrencies.map((currency) => <option key={currency} value={currency}>{currency}</option>)}</select></div>}
          </div>}
          {executionOperation === 'monitor' && <div className="phase10-form-row">
            <div className="field"><label className="field-label" htmlFor="phase10-monitor-origin">Monitoring interval origin</label><input className="input" type="date" id="phase10-monitor-origin" value={monitoringOrigin} onChange={(event) => setMonitoringOrigin(event.target.value)} /></div>
            <div className="field"><label className="field-label" htmlFor="phase10-monitor-label">Labels available at</label><input className="input" type="date" id="phase10-monitor-label" value={monitoringLabelAsOf} onChange={(event) => setMonitoringLabelAsOf(event.target.value)} /></div>
            <small>Origin must be before label availability, and label availability must not exceed the selected cutoff.</small>
          </div>}
          {['develop', 'retrain', 'evaluate', 'monitor'].includes(executionOperation) && <label className="phase10-confirm"><input type="checkbox" checked={authorizeTest} onChange={(event) => setAuthorizeTest(event.target.checked)} disabled={busy} /> I explicitly authorize the independent TEST evaluation required by this operation. This does not waive source-closure or model-eligibility checks.</label>}
          {descriptiveMoneyReady && <label className="phase10-confirm"><input type="checkbox" checked={descriptiveMoney} onChange={(event) => {
            setDescriptiveMoney(event.target.checked);
            if (!event.target.checked) {
              setHistoryCurrency('');
              setFunctionalMeasure('rate');
            }
          }} disabled={busy} /> Include descriptive monetary summaries from the approved mapping and preparation.</label>}
          {dependencyModules.length > 0 && <div className="phase10-dependency-confirmation">
            <Notice>{dependencyModulesConfirmable ? `Backend-confirmable dependencies for this exact run: ${dependencyModules.join(', ')}.` : `The exact dependency set ${dependencyModules.join(', ')} is not eligible for confirmation under the original sufficiency assessment.`}</Notice>
            {dependencyModulesConfirmable && <button className="button secondary" disabled={busy || !currentRun || executionOperation !== 'predict' || !executionModel || !executionEvidence} onClick={() => void confirmDependencies()}>{hasCurrentDependencyApproval ? 'Exact request confirmed' : 'Confirm exact prediction request'} <ShieldCheck /></button>}
            {dependencyAcknowledgment && !hasCurrentDependencyApproval && <Notice error>The prior acknowledgment was cleared because the request selections changed.</Notice>}
          </div>}
          <div className="hosted-actions">
            <button className="button" disabled={busy || !currentRun || moduleScopeMismatch || !availableWorkflowOperations.includes(executionOperation) || (executionOperation === 'descriptive' && !descriptiveSectionsReady) || (dependencyModules.length > 0 && (!dependencyModulesConfirmable || !hasCurrentDependencyApproval))} onClick={() => void runAnalysis()}>Run this approved analysis <Sparkles /></button>
            <Link className="button secondary" to="/customer-dashboard">Open saved results</Link>
          </div>
        </>}
        {active.job_id && <div className="hosted-alert" role="status">Job {active.job_id.slice(0, 8)} · {active.status.replaceAll('_', ' ')} · {active.progress_stage}{['queued', 'running'].includes(active.status) && <button className="button ghost" type="button" disabled={busy || cancelJobOperation.isPending} onClick={() => void cancelActiveJob()}>Request cancellation</button>}</div>}
      </Panel>}

      {active.status === 'completed' && active.result_id && <Panel title="6. Saved analysis result" wide note="Results are immutable. Open the results area for section delivery, customer retrieval, reports, and authorized forecasts; merely viewing a model does not retrain or evaluate it.">
        <Link className="button secondary" to={`/customer-dashboard?result=${encodeURIComponent(active.result_id)}`}>Open saved result</Link>
        {statistics ? <>
          <div className="hosted-stats">
            <div className="hosted-stat"><span>Customers</span><strong>{statistics.customers?.toLocaleString() ?? '—'}</strong></div>
            <div className="hosted-stat"><span>Verified purchases</span><strong>{statistics.verified_purchases?.toLocaleString() ?? '—'}</strong></div>
            <div className="hosted-stat"><span>Repeat customers</span><strong>{statistics.repeat_customers?.toLocaleString() ?? '—'}</strong></div>
            <div className="hosted-stat"><span>Observation verified</span><strong>{statistics.observation_verified ? 'Yes' : 'No'}</strong></div>
          </div>
          <p className="hosted-muted">Source rows: {statistics.source_rows?.toLocaleString() ?? '—'} · canonical rows: {statistics.canonical_rows?.toLocaleString() ?? '—'} · duplicates removed: {statistics.duplicate_rows?.toLocaleString() ?? '—'} · quarantined: {statistics.quarantined_rows?.toLocaleString() ?? '—'} · rejected: {statistics.rejected_rows?.toLocaleString() ?? '—'}.</p>
          {statistics.unavailable_fields?.length ? <Notice>Not available: {statistics.unavailable_fields.join(', ')}.</Notice> : null}
        </> : hasSavedStatistics ? <div className="skeleton" aria-label="Loading descriptive statistics" /> : null}
      </Panel>}
    </div>}
  </div>;
}
