import { describe, expect, it } from 'vitest';
import {
  approvalBinding,
  buildRunRequest,
  modulesForScope,
  sectionsForRun,
  structuredApiError,
} from './phase10-workflow-requests';
import { createReference } from './customer-campaign';

describe('Phase 10 request builders', () => {
  it('carries the trusted evidence selector for descriptive cohorts', () => {
    const request = buildRunRequest({ selectedSections: ['cohorts'], outputs: [], cutoff: '2026-01-01T00:00:00Z',
      horizons: [], operation: 'descriptive', evidenceId: 'reviewed-source-evidence', authorizeTest: false, descriptiveMoney: false });
    expect(request.execution).toEqual({ operation: 'descriptive', evidence_id: 'reviewed-source-evidence' });
    expect(request.production_request.analysis.cohort_closure).toBeUndefined();
  });
  it('binds approved gross reference rows to an exposure request without converting decimal amounts', () => {
    const cutoff = '2026-01-01T00:00:00Z';
    const reference = createReference({ id: 'Approved plan', method: 'approved_user_scenario', evidence: 'Reviewed plan',
      interpretation: 'Comparable gross amounts', limitations: '', amounts: 'Customer 1\t123.4500\nCustomer 2\t0' }, 'a'.repeat(64), cutoff, 7, 'GBP');
    expect(reference.amounts).toEqual({ 'Customer 1': '123.4500', 'Customer 2': '0' });
    const request = buildRunRequest({ selectedSections: ['exposure'], outputs: ['unconditional_revenue'], cutoff,
      horizons: [7], operation: 'predict', authorizeTest: false, descriptiveMoney: false, reference });
    expect(request.production_request.analysis.reference).toEqual(reference);
  });

  it('propagates selected sections and forecast modules using the generated contract vocabulary', () => {
    expect(modulesForScope(
      ['statistics', 'behavior', 'forecasts', 'cohorts'],
      ['purchase_probability', 'stochastic_retention'],
    )).toEqual(['segmentation', 'stochastic_retention', 'purchase_clock', 'behavior_change']);
  });

  it('adds forecast and trajectory prerequisites without inventing output selections', () => {
    expect(sectionsForRun(['statistics', 'exposure', 'functional'])).toEqual([
      'statistics', 'forecasts', 'exposure', 'trajectories', 'functional',
    ]);
    expect(() => buildRunRequest({
      selectedSections: ['statistics', 'exposure'],
      outputs: [],
      cutoff: '2026-01-01T00:00:00Z',
      horizons: [],
      operation: 'descriptive',
      authorizeTest: false,
      descriptiveMoney: false,
    })).toThrow(/Choose at least one forecast output/);
  });

  it('builds one run object for dependency confirmation and eventual submission', () => {
    const run = buildRunRequest({
      selectedSections: ['statistics', 'forecasts'],
      outputs: ['purchase_probability', 'unconditional_revenue'],
      cutoff: '2026-01-01T00:00:00Z',
      horizons: [30, 60],
      operation: 'develop',
      workflowRevision: 3,
      datasetVersion: 'a'.repeat(64),
      evidenceId: 'source-evidence-from-capabilities',
      trainingHorizon: 60,
      currency: 'GBP',
      authorizeTest: true,
      descriptiveMoney: true,
    });
    expect(run).toEqual({
      production_request: {
        analysis: {
          sections: ['statistics', 'forecasts'],
          cutoff: '2026-01-01T00:00:00Z',
          horizons: [30, 60],
        },
        forecast_outputs: ['purchase_probability', 'unconditional_revenue'],
        authorize_test: true,
        descriptive_money: true,
      },
      execution: {
        operation: 'develop',
        workflow_revision: 3,
        approved_dataset_version: 'a'.repeat(64),
        evidence_id: 'source-evidence-from-capabilities',
        training_horizon_days: 60,
        currency: 'GBP',
      },
    });
    const confirmed = {
      ...run,
      execution: { ...run.execution, acknowledgment_reference: 'server-issued-reference' },
    };
    expect(approvalBinding(run, ['reliability'])).not.toBe(approvalBinding(confirmed, ['reliability']));
    expect(approvalBinding(run, ['reliability', 'explainability'])).toBe(
      approvalBinding(run, ['explainability', 'reliability']),
    );
  });

  it('binds lifecycle checkpoints to the exact request for the lifecycle section', () => {
    const build = (lifecycleCutoffs: string[]) => buildRunRequest({
      selectedSections: ['lifecycle'],
      outputs: [],
      cutoff: '2026-02-01T00:00:00Z',
      horizons: [],
      operation: 'descriptive',
      lifecycleCutoffs,
      authorizeTest: false,
      descriptiveMoney: false,
    });
    const initial = build(['2026-01-01T00:00:00Z', '2026-01-20T00:00:00Z']);
    const changed = build(['2026-01-01T00:00:00Z', '2026-01-21T00:00:00Z']);
    expect(initial.execution?.lifecycle_cutoffs).toEqual(['2026-01-01T00:00:00Z', '2026-01-20T00:00:00Z']);
    expect(approvalBinding(initial, [])).not.toBe(approvalBinding(changed, []));
  });

  it('does not authorize TEST for descriptive or prediction-only runs', () => {
    for (const operation of ['descriptive', 'predict'] as const) {
      expect(() => buildRunRequest({
        selectedSections: ['statistics'],
        outputs: [],
        cutoff: '2026-01-01T00:00:00Z',
        horizons: [],
        operation,
        authorizeTest: true,
        descriptiveMoney: false,
      })).toThrow(/Independent TEST authorization/);
    }
  });

  it('extracts only structured backend errors', () => {
    expect(structuredApiError({ detail: { code: 'TRUSTED_SOURCE_CLOSURE_REQUIRED', message: 'Evidence missing' } }))
      .toEqual({ code: 'TRUSTED_SOURCE_CLOSURE_REQUIRED', message: 'Evidence missing' });
    expect(structuredApiError({ detail: 'Not found' })).toBeNull();
  });
});
