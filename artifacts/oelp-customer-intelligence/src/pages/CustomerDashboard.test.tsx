import { MemoryRouter } from 'react-router-dom';
import type { ReactElement } from 'react';
import { fireEvent, render as renderInTest, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
// Phase 10.3 fixture contract 1.3.0 is explicitly listed as compatible by the 1.4.0 schema.
// This fixture is imported only by this test and is never part of the runtime application.
import phase10Fixture from '../../../../docs/phase10/phase103/fixtures/responses.json';
import CustomerDashboard from './CustomerDashboard';

function render(ui: ReactElement, entry = '/customer-dashboard') {
  return renderInTest(<MemoryRouter initialEntries={[entry]}>{ui}</MemoryRouter>);
}

const api = vi.hoisted(() => ({
  section: vi.fn(),
  sectionPage: vi.fn(),
  forecastPage: vi.fn(),
  directoryPage: vi.fn(),
  campaign: vi.fn(),
  confirmDependencies: vi.fn(),
  workflowData: null as Record<string, unknown> | null,
  exportCreate: vi.fn(),
  exportDownload: vi.fn(),
  customerDetail: vi.fn(),
  customerProfile: null as Record<string, unknown> | null,
  compare: vi.fn(),
  models: [] as Array<Record<string, unknown>>,
  additionalResult: null as Record<string, unknown> | null,
  modelId: null as string | null,
  workflowRevision: 1,
  availability: [] as Array<Record<string, unknown>>,
  comparison: null as Record<string, unknown> | null,
  savedSections: [] as Array<Record<string, unknown>>,
  savedPayloads: {} as Record<string, Record<string, unknown> | null>,
  datasetVersion: '',
  cutoff: '',
}));

vi.mock('@workspace/api-client-react', () => ({
  getListPhase10ResultsQueryKey: () => ['phase10-results'],
  getListPhase10ModelsQueryKey: () => ['phase10-models'],
  getGetIngestionWorkflowQueryKey: (id: string) => ['ingestion-workflow', id],
  getGetPhase10ResultQueryKey: (id: string) => ['phase10-result', id],
  getGetPhase10CustomerQueryKey: (id: string, customerId: string) => ['phase10-customer', id, customerId],
  getGetPhase10SectionQueryKey: (id: string, section: string) => ['phase10-section', id, section],
  useListPhase10Results: () => ({
    data: {
        results: [{
        id: '11111111-1111-4111-8111-111111111111',
        result_id: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
        dataset_version: api.datasetVersion,
        cutoff: api.cutoff,
        contract_version: '1.4.0',
        model_id: null,
        status: 'AVAILABLE',
        sections: api.savedSections,
        availability: [],
        section_artifact_counts: {},
        }, ...(api.additionalResult ? [api.additionalResult] : [])],
    },
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
  useGetPhase10Result: () => ({
    data: {
      result_id: 'synthetic-fixture-result-digest',
      dataset_version: api.datasetVersion,
      cutoff: api.cutoff,
      contract_version: '1.4.0',
      model_id: api.modelId,
      status: 'AVAILABLE',
      sections: api.savedSections,
      availability: api.availability,
      section_artifact_counts: {},
    },
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
  useGetPhase10Customer: () => ({
    data: api.customerProfile,
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
  useListPhase10Models: () => ({
    data: { models: api.models },
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
  useGetIngestionWorkflow: (_id: string, options: { query: { enabled: boolean } }) => ({
    data: options.query.enabled ? { revision: api.workflowRevision, ...api.workflowData } : undefined,
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
  useCompareSavedPhase10Results: (resultId: string, params: { source_result_id: string }, options: { query: { enabled: boolean } }) => {
    api.compare(resultId, params, options.query);
    return {
      data: options.query.enabled ? api.comparison : undefined,
      isLoading: false,
      isError: false,
      refetch: vi.fn(),
    };
  },
  useGetPhase10Section: (resultId: string, section: string, options: { query: { enabled: boolean } }) => {
    api.section(resultId, section, options.query);
    return {
      data: options.query.enabled ? api.savedPayloads[section] ?? undefined : undefined,
      isLoading: false,
      isError: false,
      refetch: vi.fn(),
    };
  },
  pagePhase10Forecasts: api.forecastPage,
  pagePhase10Directory: api.directoryPage,
  pagePhase10Section: api.sectionPage,
  submitPhase10Campaign: api.campaign,
  confirmPhase10Dependencies: api.confirmDependencies,
  createPhase10Export: api.exportCreate,
  downloadPhase10Export: api.exportDownload,
  getPhase10Customer: api.customerDetail,
}));

const approvedExample = phase10Fixture.examples[0];
const forecastExample = phase10Fixture.examples[2];

describe('CustomerDashboard private saved results', () => {
  beforeEach(() => {
    api.section.mockReset();
    api.sectionPage.mockReset();
    api.sectionPage.mockResolvedValue({ rows: [], returned_count: 0, total_population: null, matching_population: null, continuation: null });
    api.forecastPage.mockReset();
    api.forecastPage.mockResolvedValue({ rows: [] });
    api.directoryPage.mockReset();
    api.campaign.mockReset();
    api.confirmDependencies.mockReset();
    api.workflowData = null;
    api.exportCreate.mockReset();
    api.exportDownload.mockReset();
    api.customerDetail.mockReset();
    api.customerProfile = null;
    api.compare.mockReset();
    api.models = [];
    api.additionalResult = null;
    api.modelId = null;
    api.workflowRevision = 1;
    api.availability = [
      { section: 'forecasts', output: 'purchase_probability', horizon_days: 45, currency: 'GBP', state: 'AVAILABLE' },
      { section: 'forecasts', output: 'unconditional_revenue', horizon_days: 30, currency: 'USD', state: 'AVAILABLE' },
    ];
    api.comparison = null;
    api.savedSections = approvedExample.modules as Array<Record<string, unknown>>;
    api.savedPayloads = approvedExample.payloads as Record<string, Record<string, unknown> | null>;
    api.datasetVersion = approvedExample.dataset_version;
    api.cutoff = approvedExample.cutoff;
  });

  it('provides keyboard-accessible navigation across every saved-result view', async () => {
    render(<CustomerDashboard />);

    const nav = screen.getByRole('navigation', { name: 'Analysis section navigation' });
    expect(within(nav).getAllByRole('button')).toHaveLength(19);
    const businessAreas = [
      ['Business Overview', 2],
      ['Customer Segmentation', 3],
      ['Customer Retention and Churn', 7],
      ['Revenue and Customer Value', 3],
      ['Customer Profiles', 4],
    ] as const;
    expect(Array.from(nav.querySelectorAll('.oelp-category-head > span:first-child')).map((node) => node.textContent))
      .toEqual(businessAreas.map(([label]) => label));
    for (const [label, count] of businessAreas) {
      expect(within(within(nav).getByRole('region', { name: label })).getAllByRole('button')).toHaveLength(count);
    }
    expect(screen.getByRole('button', { name: /Business performance summary/ }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByRole('button', { name: /Customer segments/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /Dataset changes/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Adaptive RF\/RFM|Stochastic retention|Personalized Purchase Clock|Prediction reliability|Functional data analysis/ })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /Forecast reliability/ }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'reliability', { enabled: false, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'reliability'] }));
    expect(screen.getByLabelText('Saved result state: NOT_REQUESTED')).toBeTruthy();
    expect(screen.getAllByText(/The saved reliability module is NOT_REQUESTED/).length).toBeGreaterThan(0);
  });

  it('renders only persisted statistics fields and keeps internal result identifiers separate', async () => {
    render(<CustomerDashboard />);

    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'statistics', { enabled: true, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'statistics'] }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'insights', { enabled: false, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'insights'] }));
    const overview = screen.getByLabelText('Persisted Business performance summary details');
    expect(within(overview).getByText('Customers').nextElementSibling?.textContent).toBe('72');
    expect(within(overview).getByText('Verified purchases').nextElementSibling?.textContent).toBe('1360');
    expect(screen.getByText('Saved insights state: NOT_REQUESTED')).toBeTruthy();
    expect(screen.queryByText('11111111-1111-4111-8111-111111111111')).toBeNull();
    expect(screen.queryByText('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa')).toBeNull();
    expect(screen.queryByText(api.datasetVersion)).toBeNull();
    expect(screen.getByText(/Private results are separate from the public historical research demo/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Data quality/ }));
    expect(screen.getByRole('heading', { name: 'Data quality' })).toBeTruthy();
    expect(screen.getByText('Rejected rows')).toBeTruthy();
  });

  it('loads the saved segmentation projection for the business revenue view', async () => {
    api.savedSections = [
      { module: 'statistics', state: 'AVAILABLE', reasons: [], limitations: [] },
      { module: 'segmentation', state: 'AVAILABLE', reasons: [], limitations: [] },
    ];
    api.savedPayloads = {
      statistics: {
        business_kpis: {
          status: 'available',
          observation: { start: null, end_exclusive: '2025-07-01T00:00:00Z', coverage: null, left_truncation: 'unknown' },
          limitations: [],
          unique_customers: 530,
          completed_purchases: 10424,
          single_purchase_customers: 0,
          repeat_customers: 530,
          repeat_purchase_rate: { value: 1, numerator: 530, denominator: 530 },
        },
        monetary_kpis: {
          status: 'available',
          observation: { start: null, end_exclusive: '2025-07-01T00:00:00Z', coverage: null, left_truncation: 'unknown' },
          limitations: [],
          by_currency: [{
            status: 'available',
            currency: 'GBP',
            gross_purchase_revenue: '6156361',
            average_transaction_value: '590.594877',
            monetary_purchase_count: 10424,
            eligible_purchase_count: 10424,
            monetary_coverage: 1,
          }],
        },
      },
      segmentation: {
        revenue_contribution: {
          status: 'available',
          observation: { start: null, end_exclusive: '2025-07-01T00:00:00Z', coverage: null, left_truncation: 'unknown' },
          limitations: [],
          currency: 'GBP',
          assignment_coverage: 1,
          assigned_customer_count: 530,
          unassigned_customer_count: 0,
          segments: [{
            segment_id: 'rfm-1',
            label: 'High value',
            customer_count: 53,
            monetary_purchase_count: 1,
            eligible_purchase_count: 1,
            monetary_coverage: 1,
            gross_purchase_revenue: '1464907',
            revenue_contribution_percentage: 23.795,
          }],
        },
      },
    };
    render(<CustomerDashboard />);

    await waitFor(() => expect(api.section).toHaveBeenCalledWith(
      '11111111-1111-4111-8111-111111111111',
      'segmentation',
      { enabled: true, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'segmentation'] },
    ));
    expect(screen.getByText('Average transaction value')).toBeTruthy();
    expect(screen.getByText('£590.59')).toBeTruthy();
    expect(screen.getByRole('rowheader', { name: 'High value' })).toBeTruthy();
    expect(screen.getByText('£1,464,907.00')).toBeTruthy();
  });

  it('renders a saved advanced behavior module using the approved repository fixture without exposing customer rows', async () => {
    const savedCustomerId = String((approvedExample.payloads.behavior?.rows as Array<Record<string, unknown>>)[0].customer_id);
    const savedArtifactId = String(approvedExample.payloads.behavior?.artifact_id);
    render(<CustomerDashboard />);

    fireEvent.click(screen.getByRole('button', { name: /Changes in customer behavior/ }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'behavior', { enabled: true, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'behavior'] }));

    const behaviorView = screen.getByLabelText('Persisted Changes in customer behavior details');
    expect(within(behaviorView).getByText(/improvement: 30/)).toBeTruthy();
    expect(within(behaviorView).getByText(/deterioration: 18/)).toBeTruthy();
    expect(screen.queryByText(savedCustomerId)).toBeNull();
    expect(screen.queryByText(savedArtifactId)).toBeNull();
    expect(screen.queryByText(/"artifact_id"/)).toBeNull();
  });

  it('renders persisted purchase forecasts without exposing customer or artifact references', async () => {
    api.savedSections = forecastExample.modules as Array<Record<string, unknown>>;
    api.savedPayloads = forecastExample.payloads as Record<string, Record<string, unknown> | null>;
    api.datasetVersion = forecastExample.dataset_version;
    api.cutoff = forecastExample.cutoff;
    const forecasts = forecastExample.payloads.forecasts!;
    const reliability = forecastExample.payloads.reliability!;
    const firstTiming = (forecasts.timing as Array<Record<string, unknown>>)[0];
    const firstMonetary = (forecasts.monetary as Array<Record<string, unknown>>)[0];
    const firstReliabilityCustomerId = String((reliability.customers as Array<Record<string, unknown>>)[0].customer_id);
    const savedCustomerId = String(firstTiming.customer_id);
    const savedArtifactId = String(forecasts.artifact_id);
    const firstForecastCustomerId = String((firstMonetary.forecast as Record<string, unknown>).customer_id);
    const reliabilityArtifactId = String(reliability.artifact_id);

    render(<CustomerDashboard />);

    fireEvent.click(screen.getByRole('button', { name: /Purchase timing/ }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'forecasts', { enabled: true, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'forecasts'] }));
    const clockView = screen.getByLabelText('Persisted Purchase timing details');
    expect(within(clockView).getByText('Saved purchase-clock records')).toBeTruthy();
    expect(within(clockView).getByText(/horizon days:/)).toBeTruthy();
    expect(within(clockView).getByText(/typical completed gap days:/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Purchase likelihood/ }));
    const forecastView = screen.getByLabelText('Persisted Purchase likelihood details');
    expect(within(forecastView).getByText('Saved purchase probability records')).toBeTruthy();
    expect(within(forecastView).getByText(/no purchase probability:/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Customer purchase value/ }));
    const valueView = screen.getByLabelText('Persisted Customer purchase value details');
    expect(within(valueView).getByText('Saved purchase-value records')).toBeTruthy();
    expect(within(valueView).getByText(/direct estimate amount:/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Forecast reliability/ }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'reliability', { enabled: true, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'reliability'] }));
    const reliabilityView = screen.getByLabelText('Persisted Forecast reliability details');
    expect(within(reliabilityView).getByText('Persisted horizon evidence')).toBeTruthy();
    expect(within(reliabilityView).getByText(/score brier:/)).toBeTruthy();
    expect(screen.queryByText(savedCustomerId)).toBeNull();
    expect(screen.queryByText(firstForecastCustomerId)).toBeNull();
    expect(screen.queryByText(savedArtifactId)).toBeNull();
    expect(screen.queryByText(firstReliabilityCustomerId)).toBeNull();
    expect(screen.queryByText(reliabilityArtifactId)).toBeNull();
  });

  it('does not request a module absent from the saved result and presents its section-specific limitation', async () => {
    api.savedSections = approvedExample.modules
      .filter((module) => module.module !== 'drift') as Array<Record<string, unknown>>;
    render(<CustomerDashboard />);

    fireEvent.click(screen.getByRole('button', { name: /Dataset changes/ }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'drift', { enabled: false, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'drift'] }));
    expect(screen.getByText('Module absent from saved result')).toBeTruthy();
    expect(screen.getByText('No persisted drift module is available in this result.')).toBeTruthy();
  });

  it('compares two saved results through the owner-checked read-only endpoint without displaying IDs', async () => {
    api.additionalResult = {
      id: '22222222-2222-4222-8222-222222222222',
      dataset_version: 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',
      cutoff: '2024-02-01T00:00:00Z',
      contract_version: '1.4.0',
      model_id: null,
      status: 'AVAILABLE',
    };
    api.comparison = {
      source: { cutoff: '2024-01-01T00:00:00Z' },
      destination: { cutoff: '2024-02-01T00:00:00Z' },
      statistics_change: { customers: 5, repeat_customers: 0 },
      comparable_forecast_scopes: [{ output: 'purchase_probability', horizon_days: 30, currency: null }],
      reasons: [],
    };
    render(<CustomerDashboard />);

    fireEvent.change(screen.getByLabelText('Compare against a saved result'), {
      target: { value: '22222222-2222-4222-8222-222222222222' },
    });
    const comparison = screen.getByLabelText('Saved result comparison');
    await waitFor(() => expect(within(comparison).getByText('Customers').nextElementSibling?.textContent).toBe('+5'));
    expect(within(comparison).getByText('Repeat customers').nextElementSibling?.textContent).toBe('0');
    expect(within(comparison).getByText(/purchase probability · 30 days/)).toBeTruthy();
    expect(api.compare).toHaveBeenCalledWith(
      '11111111-1111-4111-8111-111111111111',
      { source_result_id: '22222222-2222-4222-8222-222222222222' },
      { enabled: true },
    );
    expect(screen.queryByText('22222222-2222-4222-8222-222222222222')).toBeNull();
    expect(screen.queryByText('bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb')).toBeNull();
  });

  it('submits a typed campaign request using an existing saved model and an allowed result scope', async () => {
    api.modelId = '66666666-6666-4666-8666-666666666666';
    api.models = [{
      id: api.modelId,
      workflow_id: '44444444-4444-4444-8444-444444444444',
      evidence_id: '55555555-5555-4555-8555-555555555555',
      created_at: '2026-01-01T00:00:00Z',
    }];
    api.workflowRevision = 7;
    api.availability = [
      { section: 'forecasts', output: 'purchase_probability', horizon_days: 30, currency: null, state: 'AVAILABLE' },
    ];
    api.campaign.mockResolvedValue({
      job_id: 'server-job-private-id',
      status: 'queued',
      export_url: 'https://private-storage.example/object',
    });
    render(<CustomerDashboard />);

    await screen.findByRole('heading', { name: 'Submit a retention campaign scenario' });
    expect(screen.getByLabelText('Campaign budget currency')).toBeTruthy();
    expect(within(screen.getByLabelText('Campaign ranking')).queryByRole('option', { name: 'expected gross' })).toBeNull();
    fireEvent.change(screen.getByLabelText('Campaign budget currency'), { target: { value: 'INR' } });
    fireEvent.change(screen.getByLabelText('Default contact and intervention cost'), { target: { value: '2.50' } });
    fireEvent.change(screen.getByLabelText('Scenario ID'), { target: { value: 'spring-contact' } });
    fireEvent.change(screen.getByLabelText('Scenario budget'), { target: { value: '250' } });
    fireEvent.click(screen.getByRole('button', { name: 'Submit scenario' }));

    await waitFor(() => expect(api.campaign).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/queued/)).toBeTruthy();
    expect(screen.queryByText('server-job-private-id')).toBeNull();
    expect(screen.queryByText(/private-storage\.example/)).toBeNull();
    expect(api.campaign).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', {
      campaign: {
        currency: 'INR',
        days: 30,
        default_contact_and_intervention_cost: '2.50',
        maximum_contacts: 100,
        ranking: 'nonpurchase_risk',
        scenarios: [{ scenario_id: 'spring-contact', budget: '250' }],
      },
      execution: {
        operation: 'predict',
        workflow_revision: 7,
        approved_dataset_version: api.datasetVersion,
        model_id: api.modelId,
        evidence_id: '55555555-5555-4555-8555-555555555555',
      },
    });
  });

  it('opens the authorized result linked from a completed workflow', async () => {
    const linked = '22222222-2222-4222-8222-222222222222';
    api.additionalResult = {
      id: linked, dataset_version: 'b'.repeat(64), cutoff: '2025-07-01T00:00:00Z', status: 'AVAILABLE',
    };
    render(<CustomerDashboard />, '/customer-dashboard?result=' + linked);
    await waitFor(() => expect(api.section).toHaveBeenCalledWith(linked, 'statistics', expect.anything()));
    expect(screen.getByRole('button', { pressed: true, name: /2025-07-01T00:00:00Z.*Saved dataset snapshot/ })).toBeTruthy();
  });

  it('links a signed forecast version to its governed model and confirms the exact exposure scenario', async () => {
    const modelId = '66666666-6666-4666-8666-666666666666';
    const workflowId = '44444444-4444-4444-8444-444444444444';
    api.modelId = 'd'.repeat(64);
    api.models = [{id: modelId, model_version: api.modelId, workflow_id: workflowId,
      evidence_id: '55555555-5555-4555-8555-555555555555', created_at: '2026-01-01T00:00:00Z'}];
    api.workflowData = {
      prepared_manifest: { modules: ['purchase_clock', 'next_purchase_amount'] },
      assessment: { sufficiency: { decisions: [{ module: 'retention_optimization', state: 'UNAVAILABLE', reason_code: 'dependency_unavailable' }] } },
    };
    api.availability = [
      { section: 'forecasts', output: 'purchase_probability', horizon_days: 30, currency: null, state: 'AVAILABLE' },
      { section: 'forecasts', output: 'unconditional_revenue', horizon_days: 30, currency: 'GBP', state: 'AVAILABLE' },
      { section: 'forecasts', output: 'conditional_spending', horizon_days: 30, currency: 'GBP', state: 'AVAILABLE' },
    ];
    api.confirmDependencies.mockResolvedValue({ acknowledgment_reference: 'exact-consent-from-server' });
    api.campaign.mockResolvedValue({ job_status: 'queued' });
    render(<CustomerDashboard />);
    const rankings = screen.getByLabelText('Campaign ranking');
    expect(within(rankings).getAllByRole('option')).toHaveLength(5);
    fireEvent.change(rankings, { target: { value: 'exposure' } });
    fireEvent.change(screen.getByLabelText('Default contact and intervention cost'), { target: { value: '0.10' } });
    fireEvent.change(screen.getByLabelText('Separate intervention cost'), { target: { value: '0.20' } });
    fireEvent.change(screen.getByLabelText('Customer cost overrides'), { target: { value: 'customer-A\t1.25' } });
    fireEvent.change(screen.getByLabelText('Scenario ID'), { target: { value: 'spring' } });
    fireEvent.change(screen.getByLabelText('Scenario budget'), { target: { value: '50' } });
    fireEvent.change(screen.getByLabelText('Reference ID'), { target: { value: 'reviewed-spring-plan' } });
    fireEvent.change(screen.getByLabelText('Reference evidence'), { target: { value: 'Reviewed plan version 2' } });
    fireEvent.change(screen.getByLabelText('Reference interpretation'), { target: { value: 'Gross purchase reference' } });
    fireEvent.change(screen.getByLabelText('Customer gross reference amounts'), { target: { value: 'customer-A\t12.30' } });
    const consent = screen.getByRole('checkbox', { name: /Approve the retention-optimization dependency/ });
    const submit = screen.getByRole('button', { name: 'Submit scenario' });
    expect(submit).toBeDisabled();
    fireEvent.click(consent);
    expect(submit).toBeEnabled();
    fireEvent.change(screen.getByLabelText('Scenario budget'), { target: { value: '60' } });
    expect(submit).toBeDisabled();
    fireEvent.click(consent);
    fireEvent.click(submit);

    await waitFor(() => expect(api.campaign).toHaveBeenCalledTimes(1));
    const [result, request] = api.campaign.mock.calls[0];
    expect(result).toBe('11111111-1111-4111-8111-111111111111');
    expect(request.campaign).toMatchObject({ ranking: 'exposure', currency: 'GBP',
      default_contact_and_intervention_cost: '0.30', per_customer_cost: { 'customer-A': '1.25' } });
    expect(request.reference).toMatchObject({ dataset_version: api.datasetVersion, origin: api.cutoff,
      horizon_days: 30, currency: 'GBP', amounts: { 'customer-A': '12.30' } });
    expect(request.execution).toMatchObject({ model_id: modelId, acknowledgment_reference: 'exact-consent-from-server' });
    expect(api.confirmDependencies).toHaveBeenCalledWith(workflowId, {
      modules: ['retention_optimization'],
      run: {
        production_request: { analysis: { sections: ['retention'], cutoff: api.cutoff,
          horizons: [30], campaign: request.campaign, reference: request.reference }},
        execution: expect.objectContaining({ model_id: modelId }),
      },
    });
  });

  it('validates lookup bounds and submits only the selected result and requested IDs', async () => {
    render(<CustomerDashboard />);

    fireEvent.change(screen.getByLabelText('Customer IDs'), { target: { value: 'cust-A, cust-B' } });
    fireEvent.change(screen.getAllByLabelText('Saved horizon').at(-1)!, { target: { value: '45' } });
    fireEvent.change(screen.getAllByLabelText('Saved currency').at(-1)!, { target: { value: 'GBP' } });
    fireEvent.click(screen.getByRole('button', { name: /Request customer rows/ }));

    expect(api.forecastPage).toHaveBeenCalledTimes(1);
    expect(api.forecastPage.mock.calls[0][1]).toEqual({
      output: 'purchase_probability',
      horizon_days: 45,
      customer_ids: ['cust-A', 'cust-B'],
      limit: 2,
      currency: 'GBP',
    });

    fireEvent.change(screen.getByLabelText('Customer IDs'), { target: { value: '   ' } });
    await waitFor(() => expect(screen.getByRole('button', { name: /Request customer rows/ })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: /Request customer rows/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter at least one customer ID');
    expect(api.forecastPage).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByLabelText('Customer IDs'), {
      target: { value: Array.from({ length: 201 }, (_, index) => `synthetic-${index}`).join(',') },
    });
    await waitFor(() => expect(screen.getByRole('button', { name: /Request customer rows/ })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: /Request customer rows/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('up to 200 customer IDs');
    expect(api.forecastPage).toHaveBeenCalledTimes(1);
  });

  it('follows signed customer-profile continuations with the original customer filter', async () => {
    api.directoryPage.mockResolvedValue({
      rows: [{ customer_id: 'cust-A', segment: 'returning' }],
      returned_count: 1,
      total_population: 1,
      matching_population: 1,
      continuation: null,
    });
    api.customerProfile = {
      customer_id: 'cust-A',
      directory: { segment: 'returning' },
      sections: { behavior: [{ direction: 'declining', customer_id: 'cust-A' }] },
      section_delivery: {
        behavior: {
          returned_count: 1,
          complete: false,
          continuation: 'signed-profile-page',
          total_matching: null,
          reason: 'MORE_RECORDS_AVAILABLE',
        },
      },
      forecasts: [],
    };
    api.sectionPage.mockResolvedValue({
      rows: [{ direction: 'stable', period: 2, customer_id: 'cust-A' }],
      returned_count: 1,
      total_population: 2,
      matching_population: 2,
      continuation: null,
    });
    render(<CustomerDashboard />);

    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    fireEvent.click(await screen.findByRole('button', { name: 'cust-A' }));
    await screen.findByRole('heading', { name: 'Authorized customer profile' });
    fireEvent.click(screen.getByRole('button', { name: 'Load more behavior records' }));

    await waitFor(() => expect(api.sectionPage).toHaveBeenCalledWith(
      '11111111-1111-4111-8111-111111111111',
      'behavior',
      { limit: 200, customer_id: 'cust-A', continuation: 'signed-profile-page' },
    ));
    expect(await screen.findByText('stable')).toBeTruthy();
    expect(screen.getByText(/Delivered 2 records/)).toBeTruthy();
  });

  it('keeps forecast filters unchanged across an empty advancing page', async () => {
    api.directoryPage.mockResolvedValue({
      rows: [{ customer_id: 'cust-A' }],
      returned_count: 1,
      total_population: 1,
      matching_population: 1,
      continuation: null,
    });
    api.forecastPage
      .mockResolvedValueOnce({
        rows: [], returned_count: 0, total_population: 1,
        continuation: { result_id: 'a'.repeat(64), filter_digest: 'b'.repeat(64), signature: 'c'.repeat(64), chunk: 0, offset: 0 },
      })
      .mockResolvedValueOnce({
        rows: [{ customer_id: 'cust-A', value: 0.4, horizon_days: 45, currency: 'GBP', estimand: 'purchase_probability' }],
        returned_count: 1, total_population: 1, continuation: null,
      });
    render(<CustomerDashboard />);

    fireEvent.change(screen.getByLabelText('Segment'), { target: { value: 'returning' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Request saved forecasts (1)' }));
    expect(await screen.findByText(/This page returned no customer rows/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Load next forecast page' }));

    await waitFor(() => expect(api.forecastPage).toHaveBeenCalledTimes(2));
    expect(api.forecastPage.mock.calls[1][1]).toEqual({
      output: 'purchase_probability',
      horizon_days: 45,
      customer_ids: ['cust-A'],
      limit: 200,
      currency: 'GBP',
      continuation: { result_id: 'a'.repeat(64), filter_digest: 'b'.repeat(64), signature: 'c'.repeat(64), chunk: 0, offset: 0 },
    });
    expect(await screen.findByText('0.4')).toBeTruthy();
  });

  it('surfaces structured report resource-limit codes and does not attempt a browser-made file', async () => {
    api.exportCreate.mockRejectedValue({
      data: { detail: { code: 'PDF_REPORT_RESOURCE_LIMIT', message: 'Reduce the selected sections or customers and retry.' } },
    });
    render(<CustomerDashboard />);

    fireEvent.click(screen.getByRole('button', { name: 'Create and download' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('PDF_REPORT_RESOURCE_LIMIT');
    expect(api.exportCreate).toHaveBeenCalledWith(
      '11111111-1111-4111-8111-111111111111',
      expect.objectContaining({ format: 'pdf', detail: 'aggregate' }),
    );
    expect(api.exportDownload).not.toHaveBeenCalled();
  });
});
