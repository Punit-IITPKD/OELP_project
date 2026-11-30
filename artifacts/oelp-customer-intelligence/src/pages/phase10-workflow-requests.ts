import type {
  Phase10DependencyApprovalRequestModulesItem,
  Phase10ExecutionSelectionComparisonPurpose,
  Phase10ExecutionSelectionOperation,
  Phase10FunctionalConfig,
  Phase10Phase103RequestSectionsItem,
  Phase10ProductionRequestForecastOutputsItem,
  Phase10ReferenceScenario,
  Phase10RunRequest,
} from '@workspace/api-client-react';

export type WorkflowModule = Phase10DependencyApprovalRequestModulesItem;
export type WorkflowSection = Phase10Phase103RequestSectionsItem;
export type WorkflowOperation = Phase10ExecutionSelectionOperation;
export type ForecastOutput = Phase10ProductionRequestForecastOutputsItem;

export const WORKFLOW_SECTIONS: Array<{ id: WorkflowSection; label: string; module?: WorkflowModule }> = [
  { id: 'statistics', label: 'Descriptive statistics', module: 'segmentation' },
  { id: 'segmentation', label: 'Customer segmentation', module: 'segmentation' },
  { id: 'forecasts', label: 'Timing and monetary forecasts' },
  { id: 'behavior', label: 'Behavior changes', module: 'behavior_change' },
  { id: 'reliability', label: 'Prediction reliability', module: 'reliability' },
  { id: 'explainability', label: 'Prediction explanations', module: 'explainability' },
  { id: 'exposure', label: 'Revenue exposure', module: 'revenue_at_risk' },
  { id: 'retention', label: 'Retention planning', module: 'retention_optimization' },
  { id: 'trajectories', label: 'Customer trajectories', module: 'trajectory_fda' },
  { id: 'functional', label: 'Functional analysis', module: 'trajectory_fda' },
  { id: 'lifecycle', label: 'Customer lifecycle', module: 'segmentation' },
  { id: 'cohorts', label: 'Cohort retention', module: 'stochastic_retention' },
  { id: 'insights', label: 'Business insights', module: 'segmentation' },
  { id: 'drift', label: 'Dataset comparison and drift' },
];

export const WORKFLOW_MODULES: Array<{ id: WorkflowModule; label: string }> = [
  { id: 'segmentation', label: 'Segmentation and descriptive summaries' },
  { id: 'stochastic_retention', label: 'Stochastic retention and cohorts' },
  { id: 'purchase_clock', label: 'Purchase Clock and purchase probability' },
  { id: 'next_purchase_date', label: 'Purchase-window and median-date outputs' },
  { id: 'next_purchase_amount', label: 'Conditional spending and revenue outputs' },
  { id: 'revenue_at_risk', label: 'Revenue exposure' },
  { id: 'behavior_change', label: 'Behavior change' },
  { id: 'trajectory_fda', label: 'Trajectories and functional analysis' },
  { id: 'explainability', label: 'Explainability' },
  { id: 'reliability', label: 'Reliability and drift' },
  { id: 'retention_optimization', label: 'Retention planning' },
];

export const FORECAST_OUTPUTS: Array<{ id: ForecastOutput; label: string; module: WorkflowModule; monetary: boolean }> = [
  { id: 'purchase_clock', label: 'Personalized Purchase Clock', module: 'purchase_clock', monetary: false },
  { id: 'purchase_probability', label: 'Purchase probability', module: 'purchase_clock', monetary: false },
  { id: 'stochastic_retention', label: 'Stochastic retention', module: 'stochastic_retention', monetary: false },
  { id: 'purchase_window', label: 'Conditional purchase window', module: 'next_purchase_date', monetary: false },
  { id: 'median_purchase_date', label: 'Median purchase date', module: 'next_purchase_date', monetary: false },
  { id: 'conditional_spending', label: 'Conditional horizon spending', module: 'next_purchase_amount', monetary: true },
  { id: 'unconditional_revenue', label: 'Unconditional expected gross revenue', module: 'next_purchase_amount', monetary: true },
  { id: 'next_order', label: 'Next-order value', module: 'next_purchase_amount', monetary: true },
];

export const FORECAST_MODULE_BY_OUTPUT = Object.fromEntries(
  FORECAST_OUTPUTS.map(({ id, module }) => [id, module]),
) as Record<ForecastOutput, WorkflowModule>;

const FORECAST_DEPENDENT_SECTIONS = new Set<WorkflowSection>([
  'reliability', 'explainability', 'exposure', 'retention',
]);

export function sectionsForRun(selected: WorkflowSection[]): WorkflowSection[] {
  const sections = new Set(selected);
  if ([...sections].some((section) => FORECAST_DEPENDENT_SECTIONS.has(section))) sections.add('forecasts');
  if (sections.has('functional')) sections.add('trajectories');
  const order = WORKFLOW_SECTIONS.map(({ id }) => id);
  return order.filter((section) => sections.has(section));
}

export function modulesForScope(
  selected: WorkflowSection[],
  outputs: ForecastOutput[],
  operation: WorkflowOperation = 'descriptive',
): WorkflowModule[] {
  const modules = new Set<WorkflowModule>();
  for (const section of sectionsForRun(selected)) {
    const definition = WORKFLOW_SECTIONS.find((item) => item.id === section);
    if (definition?.module) modules.add(definition.module);
  }
  for (const output of outputs) modules.add(FORECAST_MODULE_BY_OUTPUT[output]);
  if (selected.includes('drift')) {
    modules.add(operation === 'descriptive' ? 'behavior_change' : 'reliability');
  }
  // Insights are descriptive and use the base statistics/segmentation contract.
  if (!modules.size && selected.includes('insights')) modules.add('segmentation');
  return WORKFLOW_MODULES.map(({ id }) => id).filter((module) => modules.has(module));
}

export function sectionsFromModules(modules: string[]): WorkflowSection[] {
  const sectionIds = new Set<WorkflowSection>();
  for (const module of modules) {
    switch (module) {
      case 'segmentation':
        sectionIds.add('statistics');
        sectionIds.add('segmentation');
        break;
      case 'stochastic_retention':
        sectionIds.add('cohorts');
        break;
      case 'purchase_clock':
      case 'next_purchase_date':
      case 'next_purchase_amount':
        sectionIds.add('forecasts');
        break;
      case 'revenue_at_risk':
        sectionIds.add('exposure');
        break;
      case 'behavior_change':
        sectionIds.add('behavior');
        break;
      case 'trajectory_fda':
        sectionIds.add('trajectories');
        break;
      case 'explainability':
        sectionIds.add('explainability');
        break;
      case 'reliability':
        sectionIds.add('reliability');
        break;
      case 'retention_optimization':
        sectionIds.add('retention');
        break;
      default:
        break;
    }
  }
  return WORKFLOW_SECTIONS.map(({ id }) => id).filter((section) => sectionIds.has(section));
}

export function buildRunRequest(input: {
  selectedSections: WorkflowSection[];
  outputs: ForecastOutput[];
  cutoff: string;
  horizons: number[];
  operation: WorkflowOperation;
  workflowRevision?: number;
  datasetVersion?: string;
  evidenceId?: string;
  modelId?: string;
  comparisonResultId?: string;
  comparisonPurpose?: Exclude<Phase10ExecutionSelectionComparisonPurpose, null>;
  trainingHorizon?: number;
  monitoringOrigin?: string;
  monitoringLabelAsOf?: string;
  lifecycleCutoffs?: string[];
  trajectoryGrid?: { bin_days: number; bins: number; alignment: 'calendar_end' | 'customer_age'; currency?: string };
  functional?: Phase10FunctionalConfig;
  behaviorCurrency?: string;
  explanationCustomers?: string[];
  reference?: Phase10ReferenceScenario;
  currency?: string;
  authorizeTest: boolean;
  descriptiveMoney: boolean;
  acknowledgmentReference?: string;
}): Phase10RunRequest {
  const sections = sectionsForRun(input.selectedSections);
  const outputs = sections.includes('forecasts') ? [...new Set(input.outputs)] : [];
  if (sections.includes('forecasts') && !outputs.length) {
    throw new Error('Choose at least one forecast output for the selected analysis and its required dependencies.');
  }
  if (input.authorizeTest && !['develop', 'retrain', 'evaluate', 'monitor'].includes(input.operation)) {
    throw new Error('Independent TEST authorization is available only for a supported model-evaluation operation.');
  }
  const execution: NonNullable<Phase10RunRequest['execution']> = { operation: input.operation };
  if (input.operation !== 'descriptive') {
    if (input.workflowRevision !== undefined) execution.workflow_revision = input.workflowRevision;
    if (input.datasetVersion) execution.approved_dataset_version = input.datasetVersion;
  }
  if (input.evidenceId && (input.operation !== 'descriptive' || sections.includes('cohorts'))) execution.evidence_id = input.evidenceId;
  if (input.modelId && ['evaluate', 'predict', 'reassociate', 'monitor'].includes(input.operation)) {
    execution.model_id = input.modelId;
  }
  if (input.comparisonResultId) {
    execution.comparison_result_id = input.comparisonResultId;
    if (input.comparisonPurpose) execution.comparison_purpose = input.comparisonPurpose;
  }
  if (['develop', 'retrain'].includes(input.operation)) {
    if (input.trainingHorizon) execution.training_horizon_days = input.trainingHorizon;
    if (input.currency) execution.currency = input.currency;
  }
  if (input.operation === 'monitor') {
    if (input.monitoringOrigin) execution.monitoring_origin = input.monitoringOrigin;
    if (input.monitoringLabelAsOf) execution.monitoring_label_as_of = input.monitoringLabelAsOf;
  }
  if (sections.includes('lifecycle') && input.lifecycleCutoffs) {
    execution.lifecycle_cutoffs = input.lifecycleCutoffs.filter(Boolean);
  }
  if (input.acknowledgmentReference) execution.acknowledgment_reference = input.acknowledgmentReference;

  return {
    production_request: {
      analysis: {
        sections,
        cutoff: input.cutoff,
        ...(input.horizons.length ? { horizons: [...new Set(input.horizons)] } : {}),
        ...(sections.includes('trajectories') && input.trajectoryGrid ? {
          trajectories: { ...input.trajectoryGrid, minimum_observed_bins: Math.min(5, input.trajectoryGrid.bins) },
        } : {}),
        ...(sections.includes('functional') ? { functional: input.functional ?? { train_information_cutoff: input.cutoff } } : {}),
        ...(sections.includes('behavior') && input.behaviorCurrency ? { behavior: { currency: input.behaviorCurrency } } : {}),
        ...(sections.includes('explainability') && input.explanationCustomers?.length ? {
          explain_customers: [...new Set(input.explanationCustomers)],
        } : {}),
        ...(sections.includes('exposure') && input.reference ? { reference: input.reference } : {}),
      },
      forecast_outputs: outputs,
      authorize_test: input.authorizeTest,
      descriptive_money: input.descriptiveMoney,
    },
    execution,
  };
}

export function approvalBinding(
  run: Phase10RunRequest,
  modules: WorkflowModule[],
): string {
  return JSON.stringify({ run, modules: [...modules].sort() });
}

export function structuredApiError(value: unknown): { code: string; message: string } | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const detail = (value as { detail?: unknown }).detail;
  if (!detail || typeof detail !== 'object' || Array.isArray(detail)) return null;
  const fields = detail as { code?: unknown; message?: unknown };
  return typeof fields.code === 'string' && typeof fields.message === 'string'
    ? { code: fields.code, message: fields.message }
    : null;
}
